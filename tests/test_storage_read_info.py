"""Offline migration contract. Hosted policy execution is checked separately."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "supabase"
OLD = (ROOT / "migrations/20261218000100_private_artifacts.sql").read_text()
NEW = (ROOT / "migrations/20261219000100_artifact_read_info.sql").read_text()
DOWNLOAD = "storage.allow_only_operation('storage.object.get_authenticated')"
INFO = "storage.allow_only_operation('object.get_authenticated_info')"


def test_only_authenticated_info_added_to_existing_read():
    original = OLD.split("create policy ghost_artifact_read")[1].split("using (", 1)[1]
    changed = NEW.split("alter policy ghost_artifact_read on storage.objects\nusing (")[1]
    assert " ".join(changed.split()) == " ".join(
        original.replace(DOWNLOAD, f"( {DOWNLOAD} or {INFO} )").split()
    )


def test_no_privilege_or_write_policy_changes():
    assert NEW.count("alter policy") == 1
    assert "roles = array['authenticated']::name[]" in NEW and "cmd = 'SELECT'" in NEW
    assert "id = 'ghost-artifacts' and public is false" in NEW
    assert not any(term in NEW.lower() for term in (
        "create policy", "drop policy", "alter table", "grant ", "revoke ", "security definer",
        "ghost_artifact_create", "with check",
    ))
