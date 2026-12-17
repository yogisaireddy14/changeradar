from types import SimpleNamespace

from app.services.usage_scan import removed_names, scan, unverified_files


class Repo:
    def __init__(self, files): self.files = files
    def list_repository_files(self, repository, branch, limit=0): return list(self.files)
    def get_file_content(self, repository, path, ref=None, max_bytes=0): return self.files[path]


def _owner(path):
    return path.split("/")[1] if path.startswith("services/") else None


def test_renamed_shared_setting_is_traced_to_the_service_that_reads_it():
    patch = "-customer.contact.email=email\n+customer.contact.email_address=email_address\n"
    repo = Repo({
        "services/notification-service/main.py": 'to = settings["customer.contact.email"]\n',
        "services/order-service/main.py": "print('no use here')\n",
        "services/billing-service/application.properties": "customer.contact.email=own-copy\n",  # its own setting, not a use
        "docs/settings.md": "customer.contact.email explained\n",
    })
    facts, _ = scan(repo, "r", "head", [{"path": "shared/config/customer.properties", "patch": patch}], _owner, set())
    assert [f["data"]["users"] for f in facts] == [["notification-service"]]
    assert "services/notification-service/main.py:1" in facts[0]["detail"]


def test_usage_updated_in_the_pr_head_is_not_flagged():
    patch = "-customer.contact.email=email\n+customer.contact.email_address=email_address\n"
    repo = Repo({"services/notification-service/main.py": 'to = settings["customer.contact.email_address"]\n'})
    facts, _ = scan(repo, "r", "head", [{"path": "shared/config/customer.properties", "patch": patch}], _owner, set())
    assert facts == []


def test_value_changes_and_generic_words_are_not_treated_as_removed_names():
    assert removed_names("-server.port=8020\n+server.port=8101") == set()
    assert removed_names('-  "status","FOUND"\n+  "state","FOUND"') == set()
    assert removed_names("-ORDER_TIMEOUT_MS=2000\n") == {"ORDER_TIMEOUT_MS"}


def test_shared_files_ChangeRadar_cannot_interpret_are_not_verified():
    svc = SimpleNamespace(path="services/user-service", component_type="service", name="user-service", id="1")
    facts = [{"kind": "non_source_change", "file": "shared/config/flags.yaml", "data": {"removed": 1}},
             {"kind": "non_source_change", "file": "services/user-service/README.md", "data": {"removed": 0}}]
    out = unverified_files(facts, {"shared/config/flags.yaml", "services/user-service/README.md"}, [svc])
    assert [u["file"] for u in out] == ["shared/config/flags.yaml"]


def test_before_versions_are_read_where_the_pr_branched_not_at_the_moving_target_tip():
    """If main moves on after a branch is cut, the PR must not be blamed for main's newer code."""
    from app.services.change_intelligence_service import _collect_pr_fact_inputs

    reads = []

    class A:
        def get_file_content(self, repository, path, ref, max_bytes=0):
            reads.append(ref); return "x = 1\n"

    snap = SimpleNamespace(source_branch="pr/1", target_branch="main", base_sha="abc123",
                           changed_files=[SimpleNamespace(filename="services/a/main.py", status="modified", patch="-x = 0\n+x = 1\n", previous_filename=None)])
    _collect_pr_fact_inputs(A(), "r", snap)
    assert reads == ["abc123", "pr/1"]
