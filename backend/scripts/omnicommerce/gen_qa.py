"""Generate the OmniCommerce question/answer golden set from the world model.

    python gen_qa.py --repo /path/to/omnicommerce --out ../../data/omnicommerce/golden/qa.jsonl

Every case: id, dataset, category (one of the 8 knowledge categories or "unanswerable"), difficulty, question (paraphrased,
not copied from the documents), ground_truth, required_facts (short strings an answer must contain), relevant_document_ids.
A fixed share is held out (split="holdout") and must not be used for tuning prompts or retrieval.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

import omni_world as w


def gen(W: dict) -> list[dict]:
    rnd = random.Random(31)
    S, E = W["services"], W["events"]
    cases: list[dict] = []

    def add(category, difficulty, questions, truth, facts, docs):
        q = rnd.choice(questions) if isinstance(questions, list) else questions
        cases.append({"category": category, "difficulty": difficulty, "question": q, "ground_truth": truth,
                      "required_facts": [f for f in facts if f], "relevant_document_ids": docs})

    for s in S.values():
        sh, name = s.short, s.name
        lang, fw, _ = s.runtime
        # architecture
        if s.consumers:
            add("architecture", "medium", [f"If the {sh} API changes, which services could break?", f"Who depends on {name}?",
                                           f"Which services call or consume {name}?"],
                f"{name} is used by {', '.join(s.consumers)}.", s.consumers[:4], ["arch-service-dependencies", f"arch-domain-{s.domain}"])
        if s.dependencies:
            add("architecture", "easy", [f"What does {name} depend on?", f"Which services does {sh} call?", f"List the providers {name} relies on."],
                f"{name} depends on {', '.join(s.dependencies)}.", s.dependencies[:4], ["arch-service-dependencies", f"arch-domain-{s.domain}"])
        add("architecture", "easy", [f"Which domain does {name} belong to?", f"What part of the platform owns {sh}?"],
            f"{name} is in the {s.domain} domain: {s.description}.", [s.domain], [f"arch-domain-{s.domain}"])
        # source code
        add("source-code", "easy", [f"What language and framework is {name} written in?", f"Which stack does the {sh} service use?"],
            f"{name} uses {fw} on {lang}.", [fw.split()[0], lang.split()[0]], [f"code-{sh}"])
        add("source-code", "easy", [f"Where is the entry point of {name}?", f"Which file starts {sh}?"],
            f"The entry point is {s.entry_file}.", [s.entry_file.rsplit('/', 1)[-1]], [f"code-{sh}"])
        envs = [v for v in s.env_vars if v != "PORT"]
        if envs:
            add("source-code", "easy", [f"Which environment variables configure {name}?", f"What env vars does {sh} need?"],
                f"{name} reads {', '.join(s.env_vars)}.", envs[:3], [f"code-{sh}", "ops-environment-configuration"])
        if s.code_port and s.code_port != s.port:
            add("source-code", "hard", [f"Why could {name} start on the wrong port?", f"Is there a port problem in {sh}?"],
                f"The code defaults to port {s.code_port} while service.json assigns {s.port}; PORT must be set.", [str(s.code_port), str(s.port)], [f"code-{sh}", "code-conventions"])
        for rule in w.RULES.get(name, [])[:2]:
            nums = [t.strip(".,;:()") for t in rule.split() if any(ch.isdigit() for ch in t)][:2]
            keyw = [t.strip(".,;:`()") for t in rule.split() if t.isupper() and len(t) > 3][:2]
            add("source-code", "medium", [f"What business rule does {name} apply? ({rule.split()[0].lower()} …)", f"How does {sh} handle this: {rule[:60].rsplit(' ', 1)[0]}?"],
                rule, (nums + keyw)[:3] or [rule.split()[0]], [f"code-{sh}"])
        # API
        add("api", "easy", [f"Which endpoints does {name} expose?", f"What is the HTTP API of {sh}?"],
            f"GET /health, GET {s.resource}/{{id}} and POST {s.resource}.", [s.resource], [f"api-{sh}", f"openapi-{sh}"])
        add("api", "easy", [f"On which port does {name} listen?", f"What port is {sh} on?"], f"{name} uses port {s.port}.", [str(s.port)], [f"api-{sh}", "api-catalog", "ops-environment-configuration"])
        add("api", "medium", [f"What status code does POST {s.resource} return on success?", f"Does the {sh} command endpoint return 200 or 202?"],
            f"POST {s.resource} returns {'200' if s.language == 'java' else '202'}.", ["200" if s.language == "java" else "202"], [f"api-{sh}"])
        # testing
        add("testing", "medium", [f"What are the known test gaps in {name}?", f"Where is {sh} under-tested?"],
            f"See the known gaps for {name} (contract tests, event validation, repository layer).", ["contract" if s.consumers else ("schema" if any(e[0] == name for e in w.EVENTS.values()) else "Repository")], [f"test-{sh}", "test-coverage-summary"])
        # operations
        avail, p95 = w.SLO.get(s.domain, (99.5, 800))
        add("operations", "easy", [f"What is the SLO of {name}?", f"What availability and latency targets does {sh} have?"],
            f"Availability {avail}% and p95 < {p95} ms.", [str(avail), str(p95)], [f"runbook-{sh}"])
        add("operations", "medium", [f"How do I roll back {name}?", f"What is the rollback procedure for {sh}?"],
            f"Redeploy the previous image tag of {name}, then verify /health and the checkout probe.", ["previous image tag"], [f"runbook-{sh}", "ops-rollback-playbook"])
        add("operations", "medium", [f"Which alert pages on-call for {name}?", f"When does {sh} page someone?"],
            f"{sh}_error_rate above 2% for 5 minutes pages on-call.", [f"{sh}_error_rate", "2%"], [f"runbook-{sh}"])
        # database
        if s.tables:
            t, cols = next(iter(s.tables.items()))
            add("database", "easy", [f"Which datastore does {name} use?", f"Where does {sh} keep its data?"],
                f"{name} uses {', '.join(w.DB_LABEL[d] for d in s.databases)}.", [w.DB_LABEL[d].split()[0] for d in s.databases], [f"db-{sh}", "arch-system-overview"])
            add("database", "medium", [f"What columns or fields does {t} have?", f"Describe the schema of {t} in {sh}."],
                f"{t}: {', '.join(c.split()[0] for c in cols)}.", [c.split()[0] for c in cols[:4]], [f"db-{sh}"])
    for ev, e in E.items():
        add("database", "medium", [f"Who consumes the {ev} event?", f"Which services listen to {ev}?"],
            f"{ev} is produced by {e['producer']} and consumed by {', '.join(e['consumers'])}.", e["consumers"][:4], ["data-event-catalog", f"event-{ev.lower()}"])
        add("database", "easy", [f"Which service publishes {ev}?", f"Who is the producer of {ev}?"], f"{e['producer']}.", [e["producer"]], ["data-event-catalog", f"event-{ev.lower()}"])
        add("database", "medium", [f"What fields does the {ev} event carry?", f"Which properties are in {ev}?"],
            f"{', '.join(e['fields'])}; required: {', '.join(e['required'])}.", e["fields"][:4], [f"event-{ev.lower()}", "data-event-catalog"])
        add("architecture", "hard", [f"Is it safe to remove a field from {ev}?", f"What breaks if {ev} loses a property?"],
            f"No: removing or renaming a field breaks {', '.join(e['consumers'])}; publish a new version (ADR-003).", ["ADR-003"] + e["consumers"][:2], [f"event-{ev.lower()}", "adr-003"])
    for inc in W["incidents"]:
        iid = inc["id"].lower()
        add("incidents", "easy", [f"What caused {inc['id']}?", f"What was the root cause of {inc['id']}?"], inc["root_cause"], [inc["service"], inc["field"] if inc["kind"] in ("contract_break", "event_schema_drift") else inc["kind"].split("_")[0]], [iid])
        add("incidents", "medium", [f"How was {inc['id']} fixed?", f"What remediation was applied for {inc['id']}?"], inc["remediation"], [inc["remediation"].split()[0], inc["remediation"].split()[1]], [iid])
        add("incidents", "medium", [f"Which services were affected by {inc['id']}?", f"What was the blast radius of {inc['id']}?"], ", ".join(inc["affected"]), inc["affected"][:3], [iid])
        add("incidents", "hard", [f"What happened to {inc['service']} on {inc['date']}?", f"Was there an incident in {inc['service']} around {inc['date']}?"],
            f"{inc['id']} ({inc['severity']}): {inc['title']}.", [inc["id"], inc["severity"]], [iid])
    for p in W["prs"]:
        did = f"pr-{p['number']}"
        if p["type"] == "rejected":
            add("pull-requests", "medium", [f"Why was PR #{p['number']} rejected?", f"What was wrong with PR #{p['number']}?"], p["summary"], [p["summary"].split(":")[1].split()[0].strip(" ,") if ":" in p["summary"] else p["service"]], [did])
            add("pull-requests", "hard", [f"Has anyone tried to: {p['title'].lower()}?", f"Was '{p['title']}' attempted before?"], f"Yes, PR #{p['number']}, rejected: {p['summary']}", [f"#{p['number']}"], [did])
        elif p.get("role") == "fixed":
            add("pull-requests", "medium", [f"Which PR fixed {p['incident']}?", f"What change resolved {p['incident']}?"], f"PR #{p['number']}: {p['title']}.", [f"#{p['number']}"], [did, p["incident"].lower()])
        elif p.get("role") == "caused":
            add("pull-requests", "hard", [f"Which change triggered {p['incident']}?", f"What PR introduced {p['incident']}?"], f"PR #{p['number']} ({p['title']}).", [f"#{p['number']}"], [did, p["incident"].lower()])
        elif p["type"] == "feature":
            add("pull-requests", "easy", [f"What did PR #{p['number']} change?", f"Summarise PR #{p['number']}."], p["summary"], [p["service"]], [did])
    for adr in W["adrs"]:
        add("architecture", "medium", [f"What does {adr['id']} decide?", f"What is the decision in {adr['id']} ({adr['title'].lower()})?"], adr["decision"], [adr["title"].split()[0]], [adr["id"].lower(), "arch-decision-records"])
    for m in W["migrations"]:
        add("database", "medium", [f"What does migration {m['file']} of {m['service']} do?", f"Which migration of {m['service']} ran on {m['date']}?"],
            m["sql"], [m["file"].split("__")[0]], [f"db-{m['service'].replace('-service', '')}"])
    add("database", "hard", ["How does stock reservation work at the database level?", "Which stored procedure reserves stock?"],
        "reserve_stock locks the stock row, moves quantity to reserved_quantity and inserts a HELD reservation expiring in 15 minutes.", ["reserve_stock", "15 minutes"], ["db-stored-procedures"])
    add("operations", "medium", ["In what order should provider and consumer changes be deployed?", "Who deploys first when an API changes?"],
        "Providers deploy first in a backward-compatible form, then consumers, then the old form is removed (ADR-007).", ["ADR-007", "provider"], ["ops-release-process", "adr-007"])
    add("testing", "medium", ["What does the end-to-end checkout test not cover?", "Gaps in the E2E checkout test?"],
        "It does not cover REVIEW fraud decisions or payment retries.", ["REVIEW", "retries"], ["test-e2e-checkout"])
    add("api", "hard", ["How is the caller's identity passed to downstream services?", "How do services know which user made the request?"],
        "api-gateway validates the JWT and forwards the userId claim as the X-User-Id header.", ["userId", "X-User-Id"], ["api-authentication"])
    # unanswerable: plausible but not in the knowledge base
    for q in ["What Kubernetes namespace does order-service run in?", "Which Kafka topic carries OrderCreated?", "What is the AWS region of the production database?",
              "How many replicas does pricing-service run in production?", "Which GraphQL schema does the api-gateway expose?", "What is the on-call phone number for payments?",
              "Which CDN serves the product images?", "What was the revenue impact of INC-2401 in dollars?", "Which Terraform module provisions ClickHouse?",
              "What is the name of the payment provider OmniCommerce uses?", "Which mobile app version introduced the cart limit?", "What is the SLA with the shipping carrier?",
              "Which feature flag controls the pricing v2 endpoint?", "How long are audit_events retained before archiving?", "Which Grafana dashboard ID shows checkout success?",
              "Who is the product owner of loyalty-service?", "What load-balancer algorithm does the gateway use?", "Which GPU runs the demand forecast model?"]:
        cases.append({"category": "unanswerable", "difficulty": "hard", "question": q, "ground_truth": "Not documented in the knowledge base.", "required_facts": [], "relevant_document_ids": []})
    rnd.shuffle(cases)
    for i, c in enumerate(cases, 1):
        c["id"] = f"omni-qa-{i:04d}"
        c["dataset"] = "omnicommerce"
        c["suite"] = "qa"
        c["split"] = "holdout" if i % 5 == 0 else "dev"
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    W = w.load(Path(a.repo))
    cases = gen(W)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(json.dumps(c) for c in cases) + "\n")
    print(len(cases), "QA cases", dict(Counter(c["category"] for c in cases)), dict(Counter(c["split"] for c in cases)))


if __name__ == "__main__":
    main()
