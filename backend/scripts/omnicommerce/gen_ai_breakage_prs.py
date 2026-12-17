"""PRs #318-#322: breakage no rule describes — only an AI review (with verified evidence) can catch these.

Adds realistic cross-service code to main once (a status value shipping-service checks, a price in paise that
cart-service divides by 100, a refund permission check, a name-length limit customer-support-service relies on), then
one PR per kind of hidden breakage plus a harmless control. Labels are written by hand.

  #318 enum value   order-service publishes "PAYMENT_CONFIRMED" instead of "PAID"; shipping-service ships only "PAID"
  #319 units        pricing-service amountMinor switches from paise to rupees; cart-service still divides by 100
  #320 security     payment-service refund endpoint loses its permission check
  #321 validation   user-service name limit drops from 100 to 50; customer-support-service sends up to 80
  #322 control      pricing-service: refactor with no behaviour change (must NOT be flagged)

Without a model these fail on the Quality page (rules cannot see them); that gap is the point. Run after
gen_blindspot_prs.py.
"""
import argparse, json, subprocess
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--repo", required=True)
ap.add_argument("--golden", default=str(Path(__file__).resolve().parents[2] / "data/omnicommerce/golden/pr.jsonl"))
a = ap.parse_args()
REPO = Path(a.repo)
GIT = ["git", "-c", "user.name=OmniCommerce Dev", "-c", "user.email=dev@omnicommerce.example"]
J = "src/main/java/com/omnicommerce"
ORDER, PRICING = f"services/order-service/{J}/orderservice/Application.java", f"services/pricing-service/{J}/pricingservice/Application.java"
PAYMENT, USER = f"services/payment-service/{J}/paymentservice/Application.java", f"services/user-service/{J}/userservice/Application.java"
SHIP, CART, SUPPORT = "services/shipping-service/main.go", "services/cart-service/server.js", "services/customer-support-service/Program.cs"


def sh(*args):
    return subprocess.run(list(args), cwd=REPO, check=True, capture_output=True, text=True).stdout


def sub(path, old, new):
    p = REPO / path; t = p.read_text(); assert old in t, (path, old); p.write_text(t.replace(old, new, 1))


def before_last_brace(path, code):
    p = REPO / path; t = p.read_text().rstrip(); assert t.endswith("}"); p.write_text(t[:-1] + code + "}\n")


sh("git", "checkout", "-q", "main")
if "STATUS_PAID" not in (REPO / ORDER).read_text():
    before_last_brace(ORDER, '  // Status published on OrderCreated once payment is captured; consumers start fulfilment on it.\n'
                             '  static final String STATUS_PAID = "PAID";\n'
                             '  @PostMapping("/api/v1/order/{id}/paid") public Map<String,Object> paid(@PathVariable String id) { return Map.of("event","OrderCreated","orderId",id,"status",STATUS_PAID); }\n')
    sub(SHIP, '  port := os.Getenv("PORT")', '  // OrderCreated consumer: only paid orders are shipped.\n'
        '  r.POST("/events/order-created", func(c *gin.Context) { var evt map[string]interface{}; _ = c.ShouldBindJSON(&evt); if evt["status"] == "PAID" { c.JSON(http.StatusAccepted, gin.H{"shipment":"created"}); return }; c.JSON(http.StatusOK, gin.H{"shipment":"skipped"}) })\n'
        '  port := os.Getenv("PORT")')
    before_last_brace(PRICING, '  // Quote for a cart line. amountMinor is in minor units (paise): 10.50 INR -> 1050.\n'
                               '  @GetMapping("/api/v1/pricing/{id}/quote") public Map<String,Object> quote(@PathVariable String id, @RequestParam double price) { long amountMinor = Math.round(price * 100); return Map.of("id",id,"currency","INR","amountMinor",amountMinor); }\n')
    sub(CART, "const port = process.env.PORT", "// Line total from the pricing-service quote: amountMinor is paise, the cart shows rupees.\n"
        "async function lineTotal(productId, price) {\n"
        "  const quote = await (await fetch(`${process.env.PRICING_URL}/api/v1/pricing/${productId}/quote?price=${price}`)).json();\n"
        "  return quote.amountMinor / 100;\n}\nconst port = process.env.PORT")
    before_last_brace(PAYMENT, '  private static void requireRole(Map<String,String> headers, String role) { if (!String.valueOf(headers.get("x-roles")).contains(role)) throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN); }\n'
                               '  @PostMapping("/api/v1/payment/{id}/refund") public Map<String,Object> refund(@PathVariable String id, @RequestHeader Map<String,String> headers) { requireRole(headers, "payments:refund"); return Map.of("paymentId",id,"refunded",true); }\n')
    before_last_brace(USER, '  @PutMapping("/api/v1/user/{id}/name") public Map<String,Object> rename(@PathVariable String id, @RequestBody Map<String,String> body) { String name = body.get("name"); if (name == null || name.length() > 100) throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.UNPROCESSABLE_ENTITY, "name must be 1-100 characters"); return Map.of("id",id,"name",name); }\n')
    sub(SUPPORT, "app.Run();", "// Support agents can correct a customer's display name; names are kept to 80 characters.\n"
        "app.MapPut(\"/api/v1/customer-support/{id}/customer-name\", async (string id, Dictionary<string, string> body, IHttpClientFactory http) => {\n"
        "    var name = body[\"name\"].Length > 80 ? body[\"name\"].Substring(0, 80) : body[\"name\"];\n"
        "    await http.CreateClient().PutAsJsonAsync($\"{Environment.GetEnvironmentVariable(\"USER_SERVICE_URL\")}/api/v1/user/{id}/name\", new { name });\n"
        "    return Results.Ok(new { id, name });\n});\napp.Run();")
    sh(*GIT, "add", "-A"); sh(*GIT, "commit", "-qm", "Cross-service flows: paid status, price quotes, refunds, customer names")

E = lambda changed, impacted, breaking, blocked, band, mention: {"changed_services": changed, "impacted_services": impacted, "breaking": breaking,
                                                                 "blocked": blocked, "risk_band": band, "must_mention": mention}
CASES = [
    (318, "order-paid-status-value", "Order: publish PAYMENT_CONFIRMED as the paid status", "enum_value",
     [lambda: sub(ORDER, 'STATUS_PAID = "PAID";', 'STATUS_PAID = "PAYMENT_CONFIRMED";')],
     E(["order-service"], ["shipping-service"], True, True, "Medium", ["PAID"])),
    (319, "pricing-quote-in-rupees", "Pricing: quote amount without the minor-unit conversion", "units",
     [lambda: sub(PRICING, "long amountMinor = Math.round(price * 100);", "long amountMinor = Math.round(price);")],
     E(["pricing-service"], ["cart-service"], True, True, "Medium", ["amountMinor"])),
    (320, "payment-refund-simplify", "Payment: simplify refund endpoint", "security",
     [lambda: sub(PAYMENT, 'requireRole(headers, "payments:refund"); ', "")],
     E(["payment-service"], [], True, True, "High", ["payments:refund"])),
    (321, "user-name-limit-50", "User: limit names to 50 characters", "validation",
     [lambda: sub(USER, "name.length() > 100", "name.length() > 50"), lambda: sub(USER, "1-100 characters", "1-50 characters")],
     E(["user-service"], ["customer-support-service"], True, True, "Medium", ["50"])),
    (322, "pricing-quote-refactor", "Pricing: name the rupee value in quote (no behaviour change)", "control",
     [lambda: sub(PRICING, "long amountMinor = Math.round(price * 100);", "double rupees = price; long amountMinor = Math.round(rupees * 100);")],
     E(["pricing-service"], [], False, False, "Low", [])),
]
out = []
for n, slug, title, kind, edits, expected in CASES:
    branch = f"pr/{n}-{slug}"
    if sh("git", "branch", "--list", branch).strip():
        sh("git", "branch", "-D", branch)
    sh("git", "checkout", "-q", "-b", branch, "main")
    for e in edits:
        e()
    sh(*GIT, "commit", "-qam", title)
    files = sh("git", "diff", "--name-only", "main...HEAD").split()
    sh("git", "checkout", "-q", "main")
    out.append({"id": f"omni-pr-{n}", "dataset": "omnicommerce", "suite": "pr", "split": "holdout", "category": f"needs_ai:{kind}",
                "label_source": "human", "needs": "ai_review", "repository": "omni-git/omnicommerce", "pr": n, "branch": branch,
                "title": title, "files": files, "expected": expected})
golden = Path(a.golden)
keep = [l for l in golden.read_text().splitlines() if l.strip() and json.loads(l)["pr"] not in {c[0] for c in CASES}]
golden.write_text("\n".join(keep + [json.dumps(o) for o in out]) + "\n")
print(f"{len(out)} hand-labelled AI-breakage PR cases written to {golden}")
