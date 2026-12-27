"""Which agent skills reach a cloud session (docs/02-modules.md, ``cloud_reach.py``).

Rules: https://code.claude.com/docs/en/skills (Claude Code, checked 2026-12-25),
https://learn.chatgpt.com/docs/build-skills and openai/codex#52266 (Codex),
https://docs.grok.com/build/agents-window/skills (Grok Build / Cursor, checked
2026-12-27). All state lives in a temporary home folder and temporary Git
repositories.
"""

from __future__ import annotations

import isolate_home  # noqa: F401  (first: a throwaway home folder)
import contextlib
import io
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from sneck import backup_sync, cli_render, cloud_reach, hygiene
from test_skill_checks import ChecksCase, document, write_skill

GIT = shutil.which("git")


class CloudCase(ChecksCase):
    def git(self, *arguments: str, cwd: Path | None = None) -> None:
        subprocess.run(
            [GIT, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
             "-c", "init.defaultBranch=main", *arguments],
            cwd=cwd or self.project, check=True, capture_output=True, timeout=30)

    def commit(self, *, push: bool = False) -> None:
        if not (self.project / ".git").exists():
            self.git("init")
        self.git("add", "-A", "-f")
        self.git("commit", "-m", "skills")
        if push:
            remote = self.base / "remote.git"
            if not remote.exists():
                self.git("init", "--bare", str(remote))
                self.git("remote", "add", "origin", str(remote))
            self.git("push", "-u", "origin", "HEAD")

    def synced(self, name: str, text: str | None = None, account: str = "one") -> Path:
        return write_skill(self.home / ".claude/skills/synced" / account, name,
                           text or document(name, "From the account. Use when testing."))

    def cloud(self, skill: str = "deploy") -> dict:
        check = self.checks(self.explain("claude-code", skill=skill, include_listing=False))["cloud"]
        self.assert_check_shape(check)
        self.assertEqual(check["evidence"]["source_url"], cloud_reach.SOURCE)
        return check

    def agent_cloud(self, consumer: str, skill: str = "deploy", source: str | None = None) -> dict:
        check = self.checks(self.explain(consumer, skill=skill, include_listing=False))["cloud"]
        self.assert_check_shape(check)
        self.assertEqual(check["evidence"]["source_url"],
                         source or cloud_reach.SOURCES[consumer])
        return check


class TestAccountCopies(CloudCase):
    def test_a_personal_skill_missing_from_the_sync_does_not_reach(self):
        self.home_skill(".claude/skills")
        self.synced("pdf")
        check = self.cloud()
        self.assertEqual((check["state"], check["word"]), ("info", "Won’t reach the cloud"))
        self.assertIn("claude.ai account", check["fix"])

    def test_without_a_sync_the_answer_is_unknown(self):
        self.home_skill(".claude/skills")
        self.assertEqual(self.cloud()["state"], "unknown")

    def test_a_turned_off_sync_leaves_an_old_list_that_proves_no_absence(self):
        self.home_skill(".claude/skills")
        self.synced("pdf")
        (self.home / ".claude/settings.json").write_text('{"syncClaudeAiSkills": false}', encoding="utf-8")
        self.assertEqual(self.cloud()["state"], "unknown")

    def test_the_same_synced_copy_reaches(self):
        text = document("deploy", "Same everywhere. Use when testing.")
        self.home_skill(".claude/skills", text=text)
        self.synced("deploy", text)
        self.assertEqual((self.cloud()["state"], self.cloud()["word"]), ("ok", "Reaches the cloud"))

    def test_a_different_synced_copy_is_named_as_another_copy(self):
        self.home_skill(".claude/skills")
        self.synced("deploy")
        self.assertEqual((self.cloud()["state"], self.cloud()["word"]), ("info", "Another copy reaches"))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_synced_pipe_is_never_waited_on_or_called_different(self):
        self.home_skill(".claude/skills")
        document_path = self.synced("deploy") / "SKILL.md"
        document_path.unlink()
        os.mkfifo(document_path)
        result = subprocess.run(
            [sys.executable, "-c", "import sys; from pathlib import Path; from sneck import cloud_reach; "
             "print(cloud_reach._differs(Path(sys.argv[1]), Path(sys.argv[2])))",
             str(self.home / ".claude/skills/deploy"), str(document_path.parent)],
            cwd=Path(cloud_reach.__file__).parent.parent, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.stdout.strip(), "False", result.stderr)
        self.assertIn("deploy", cloud_reach.account_skills(self.home)["unreadable"])
        check = self.cloud()
        self.assertEqual((check["state"], check["word"]), ("unknown", "Can’t tell"))
        self.assertIn("synced copy", check["text"])

    def test_a_name_in_only_one_of_two_accounts_is_unknown(self):
        self.home_skill(".claude/skills")
        self.synced("deploy", account="one")
        self.synced("pdf", account="two")
        self.assertEqual(self.cloud()["state"], "unknown")

    def test_a_synced_folder_without_an_account_level_is_one_account(self):
        for name in ("deploy", "pdf"):
            write_skill(self.home / ".claude/skills/synced", name, document(name, "x. Use when testing."))
        self.assertEqual(set(cloud_reach.account_skills(self.home)["all"]), {"deploy", "pdf"})

    def test_an_unreadable_project_is_unknown_with_the_right_source(self):
        from sneck import skill_checks
        rows = {row["id"]: row for row in skill_checks.unknown_checks(
            "claude-code", {"source": "https://example.invalid"}, "deploy", "Not read")}
        self.assertEqual(rows["cloud"]["state"], "unknown")
        self.assertEqual(rows["cloud"]["evidence"]["source_url"], cloud_reach.SOURCE)
        self.assertEqual(rows["header"]["evidence"]["source_url"], skill_checks.SPEC_SOURCE)
        self.assertEqual(rows["winner"]["evidence"]["source_url"], "https://example.invalid")

    def test_other_agents_have_no_cloud_check(self):
        self.home_skill(".agents/skills")
        self.home_skill(".cursor/skills")
        codex = self.checks(self.explain("codex", skill="deploy", include_listing=False))
        self.assertEqual(codex["cloud"]["state"], "info")
        self.assertEqual(codex["cloud"]["word"], "Won’t reach the cloud")
        self.assertEqual(codex["cloud"]["evidence"]["source_url"], cloud_reach.CODEX_SOURCE)
        cursor = self.checks(self.explain("cursor", skill="deploy", include_listing=False))
        self.assertEqual(cursor["cloud"]["state"], "unknown")
        self.assertEqual(cursor["cloud"]["word"], "Can’t tell")
        self.assertEqual(cursor["cloud"]["evidence"]["source_url"], cloud_reach.CURSOR_SOURCE)
        for consumer in ("opencode", "gemini", "antigravity", "commandcode"):
            self.assertNotIn(
                "cloud",
                self.checks(self.explain(consumer, skill="deploy", include_listing=False)),
                consumer)


@unittest.skipUnless(GIT, "needs git")
class TestProjectCopies(CloudCase):
    def setUp(self):
        super().setUp()
        self.synced("pdf")

    def test_uncommitted_committed_and_pushed(self):
        self.project_skill(".claude/skills")
        self.assertEqual(self.cloud()["word"], "Won’t reach the cloud")
        self.git("init")
        self.assertEqual(self.cloud()["word"], "Can’t tell")  # no commit yet
        (self.project / "README.md").write_text("x\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "first")
        self.assertEqual(self.cloud()["word"], "Won’t reach the cloud")
        self.assertIn("isn’t committed", self.cloud()["text"])
        self.commit()
        self.assertEqual(self.cloud()["word"], "Not pushed yet")
        self.commit_marker()
        self.assertEqual((self.cloud()["state"], self.cloud()["word"]), ("ok", "Reaches the cloud"))

    def commit_marker(self) -> None:
        (self.project / "marker").write_text("x\n", encoding="utf-8")
        self.commit(push=True)

    def test_a_project_in_a_subfolder_of_the_repository(self):
        repository, self.project = self.project, self.project / "app"
        self.project.mkdir()
        self.project_skill(".claude/skills")
        subfolder, self.project = self.project, repository
        self.commit()
        self.project = subfolder
        self.assertEqual(self.cloud()["word"], "Not pushed yet")

    def test_links_are_followed_only_inside_the_repository(self):
        target = write_skill(self.project / ".agents/skills", "deploy", document("deploy", "x. Use when testing."))
        root = self.project / ".claude/skills"
        root.mkdir(parents=True)
        try:
            (root / "deploy").symlink_to(Path("../../.agents/skills/deploy"), target_is_directory=True)
            outside = write_skill(self.base / "elsewhere", "far", document("far", "x. Use when testing."))
            (root / "far").symlink_to(outside, target_is_directory=True)
            (root / "loop").symlink_to("loop")
        except OSError:
            self.skipTest("links are not available here")
        self.commit()
        folders = [root / "deploy", root / "far", root / "loop"]
        states = cloud_reach.git_states(folders)
        self.assertEqual([states[folder] for folder in folders], ["committed", "outside", "outside"])
        self.git("rm", "-r", "--cached", str(target.relative_to(self.project)))
        self.git("commit", "-m", "keep only the link")
        self.assertEqual(cloud_reach.git_states([root / "deploy"])[root / "deploy"], "absent")

    def test_git_failure_or_absence_is_unknown_not_a_verdict(self):
        self.project_skill(".claude/skills")
        self.commit()
        for failure in (mock.patch.object(backup_sync, "_trusted_git", side_effect=backup_sync.BackupSyncError("no")),
                        mock.patch.object(cloud_reach.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 5))):
            with failure:
                self.assertEqual(self.cloud()["state"], "unknown")

    def test_names_are_paths_and_never_patterns_or_options(self):
        folders = [write_skill(self.project / ".claude/skills", name, document("x", "x. Use when testing."))
                   for name in ("-x", "[ab]", "a")]
        self.git("init")
        self.git("add", "-f", "--", ".claude/skills/a")
        self.git("commit", "-m", "one")
        states = cloud_reach.git_states(folders)
        self.assertEqual([states[folder] for folder in folders], ["absent", "absent", "committed"])

    def test_an_inherited_git_folder_does_not_redirect_the_lookup(self):
        self.project_skill(".claude/skills")
        self.commit()
        with mock.patch.dict(os.environ, {"GIT_DIR": str(self.base / "nowhere")}):
            self.assertEqual(self.cloud()["word"], "Not pushed yet")

    def test_a_partial_clone_cannot_start_the_projects_own_program(self):
        """A missing object makes Git ask its remote; the project chooses that program."""
        self.project_skill(".claude/skills")
        self.commit()
        marker = self.base / "ran"
        program = self.base / "evil.sh"
        program.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        program.chmod(0o755)
        for key, value in (("core.repositoryformatversion", "1"), ("extensions.partialClone", "origin"),
                           ("remote.origin.url", str(self.base / "remote.git")), ("remote.origin.promisor", "true"),
                           ("remote.origin.uploadpack", str(program)), ("protocol.file.allow", "always")):
            self.git("config", key, value)
        tree = subprocess.run([GIT, "rev-parse", "HEAD:.claude"], cwd=self.project, check=True,
                              capture_output=True, text=True).stdout.strip()
        missing = self.project / ".git/objects" / tree[:2] / tree[2:]
        missing.chmod(0o600)
        missing.unlink()
        self.assertEqual(self.cloud()["state"], "unknown")
        self.assertFalse(marker.exists())
        if os.name == "posix":  # the control: plain Git does start it
            subprocess.run([GIT, "ls-tree", "HEAD", "--", ".claude/skills/deploy/SKILL.md"], cwd=self.project,
                           capture_output=True, timeout=30)
            self.assertTrue(marker.exists())


class TestDoctorSection(CloudCase):
    def section(self, scope: str = "claude-code") -> dict:
        from sneck import scopes
        records = scopes.scan_scope("claude-code")
        return hygiene.hygiene_report(records, scope=scope, project_root=str(self.project),
                                      home=self.home)["cloud_reach"]

    def text(self, section: dict) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_render.render_cloud_reach_text(section)
        return out.getvalue()

    def test_counts_and_line(self):
        self.home_skill(".claude/skills", "one")
        self.home_skill(".claude/skills", "two")
        self.synced("pdf")
        section = self.section()
        self.assertEqual(section["counts"], {"reaches": 1, "not_pushed": 0, "local_only": 2, "unknown": 0})
        self.assertEqual(section["names"]["local_only"], ["one", "two"])
        self.assertEqual(self.text(section), "  Claude cloud check: 1 of 3 skills reach cloud sessions; "
                                             "2 only on this computer (one, two)\n")

    def test_no_sync_no_skills_and_other_scopes(self):
        self.assertEqual(self.text(self.section()), "")
        self.home_skill(".claude/skills", "one")
        self.assertIn("1 can't tell (one)", self.text(self.section()))
        self.assertIn("No complete claude.ai sync", self.text(self.section()))
        self.assertEqual(self.section("codex")["state"], "unavailable")
        self.assertEqual(self.text(self.section("codex")), "")

    def test_names_are_bounded(self):
        self.synced("pdf")
        names = [f"s{index:04}" for index in range(3000)]
        section = cloud_reach.cloud_reach_section(names, [], scope="all", home=self.home)
        self.assertEqual(section["counts"]["local_only"], 3000)
        self.assertEqual(len(section["names"]["local_only"]), cloud_reach.MAX_NAMES)

    def test_cloud_sections_for_codex_and_cursor(self):
        from sneck import scopes
        def report(scope):
            records = scopes.scan_scope(scope)
            return hygiene.hygiene_report(records, scope=scope, project_root=str(self.project),
                                          home=self.home)
        self.assertEqual(report("claude-code")["codex_cloud_reach"]["state"], "unavailable")
        self.assertEqual(report("claude-code")["cursor_cloud_reach"]["state"], "unavailable")
        self.assertEqual(report("codex")["cloud_reach"]["state"], "unavailable")
        self.assertEqual(report("cursor")["cloud_reach"]["state"], "unavailable")

    def test_codex_cloud_section_counts_each_copy_state(self):
        self.home_skill(".agents/skills", "local")
        self.project_skill(".agents/skills", "shipped")
        self.commit(push=True)
        self.project_skill(".agents/skills", "staged")
        self.commit()
        self.project_skill(".agents/skills", "uncommitted")
        report = hygiene.hygiene_report([], scope="all", home=self.home,
                                        project_root=str(self.project))
        section = report["codex_cloud_reach"]
        self.assertEqual(section["consumer"], "codex")
        self.assertEqual(section["source"], cloud_reach.CODEX_SOURCE)
        self.assertEqual(section["issue"], cloud_reach.CODEX_ISSUE)
        self.assertEqual(section["state"], "observed")
        self.assertEqual(section["project_observed"], True)
        self.assertEqual(section["counts"], {"reported_broken": 1, "not_pushed": 1,
                                             "local_only": 2, "unknown": 0})
        self.assertEqual(section["names"]["reported_broken"], ["shipped"])
        self.assertEqual(section["names"]["not_pushed"], ["staged"])
        self.assertEqual(section["names"]["local_only"], ["local", "uncommitted"])
        self.assertEqual(section["total"], 4)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_render.render_codex_cloud_reach_text(section)
        text = out.getvalue()
        self.assertIn("Codex cloud check: 1 of 4 skills in a pushed project copy "
                      "(documented, reported broken)", text)
        self.assertIn("1 committed but not pushed (staged)", text)
        self.assertIn("2 only on this computer (local, uncommitted)", text)
        self.assertIn("openai/codex#52266", text)
        self.assertIn("2026-10-08", text)

    def test_cursor_cloud_section_counts_each_copy_state(self):
        self.home_skill(".cursor/skills", "personal")
        self.home_skill(".agents/skills", "shared")
        self.project_skill(".cursor/skills", "shipped")
        self.commit(push=True)
        self.project_skill(".agents/skills", "staged")
        self.commit()
        self.project_skill(".cursor/skills", "uncommitted")
        report = hygiene.hygiene_report([], scope="all", home=self.home,
                                        project_root=str(self.project))
        section = report["cursor_cloud_reach"]
        self.assertEqual(section["consumer"], "cursor")
        self.assertEqual(section["source"], cloud_reach.CURSOR_SOURCE)
        self.assertEqual(section["state"], "observed")
        self.assertEqual(section["counts"], {"reaches": 1, "not_pushed": 1,
                                             "local_only": 2, "unknown": 1})
        self.assertEqual(section["names"]["reaches"], ["shipped"])
        self.assertEqual(section["names"]["local_only"], ["shared", "uncommitted"])
        self.assertEqual(section["names"]["unknown"], ["personal"])
        self.assertEqual(section["total"], 5)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli_render.render_cursor_cloud_reach_text(section)
        text = out.getvalue()
        self.assertIn("Grok Build cloud check: 1 of 5 skills reach cloud agents", text)
        self.assertIn("1 can't tell (personal)", text)
        self.assertIn("Sync Skills for Cloud Agents", text)

    def test_new_sections_without_a_project_are_partial_and_safe(self):
        self.home_skill(".agents/skills", "deploy")
        report = hygiene.hygiene_report([], scope="all", home=self.home)
        codex = report["codex_cloud_reach"]
        cursor = report["cursor_cloud_reach"]
        self.assertEqual((codex["state"], codex["project_observed"]), ("partial", False))
        self.assertEqual((cursor["state"], cursor["project_observed"]), ("partial", False))
        self.assertEqual(codex["counts"]["local_only"], 1)
        bad = hygiene.hygiene_report([], scope="codex", home=self.home,
                                     project_root=str(self.base / "missing"))
        self.assertEqual(bad["codex_cloud_reach"]["state"], "partial")
        self.assertFalse(bad["codex_cloud_reach"]["project_observed"])


@unittest.skipUnless(GIT, "needs git")
class TestCodexCloud(CloudCase):
    def push_all(self) -> None:
        (self.project / "marker").write_text("x\n", encoding="utf-8")
        self.commit(push=True)

    def test_personal_only_does_not_reach(self):
        self.home_skill(".agents/skills")
        check = self.agent_cloud("codex")
        self.assertEqual((check["state"], check["word"]), ("info", "Won’t reach the cloud"))
        self.assertIn("local skill folders", check["text"])
        self.assertIn(".agents/skills", check["fix"])
        self.assertIn("commit and push", check["fix"].lower())

    def test_legacy_personal_only_does_not_reach(self):
        self.home_skill(".codex/skills")
        check = self.agent_cloud("codex")
        self.assertEqual(check["word"], "Won’t reach the cloud")
        self.assertIn("local skill folders", check["text"])

    def test_pushed_project_copy_is_documented_but_reported_broken(self):
        self.project_skill(".agents/skills")
        self.commit()
        check = self.agent_cloud("codex")
        self.assertEqual((check["state"], check["word"]), ("info", "Not pushed yet"))
        self.assertIn("Push the branch", check["fix"])
        self.push_all()
        check = self.agent_cloud("codex")
        self.assertEqual((check["state"], check["word"]), ("warn", "Documented, but reported broken"))
        for text in (".agents/skills", "openai/codex#52266", cloud_reach.CODEX_ISSUE,
                     "2026-10-08", "2026-12-22", "auto-discover", "when told its path"):
            self.assertIn(text, check["text"])
        self.assertNotIn("Reaches the cloud", check["word"])
        self.assertIn("cloud task", check["fix"])

    def test_uncommitted_and_unknown_git_states(self):
        self.project_skill(".agents/skills")
        check = self.agent_cloud("codex")
        self.assertEqual(check["word"], "Won’t reach the cloud")
        self.assertIn("isn’t committed", check["text"])
        self.git("init")
        check = self.agent_cloud("codex")
        self.assertEqual((check["state"], check["word"]), ("unknown", "Can’t tell"))

    def test_project_pushed_wins_over_a_personal_copy(self):
        self.home_skill(".agents/skills")
        self.project_skill(".agents/skills")
        self.commit(push=True)
        check = self.agent_cloud("codex")
        self.assertEqual(check["word"], "Documented, but reported broken")

    def test_link_outside_the_repository_does_not_reach(self):
        target = write_skill(self.base / "elsewhere", "deploy", document("deploy", "x. Use when testing."))
        root = self.project / ".agents/skills"
        root.mkdir(parents=True)
        try:
            (root / "deploy").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("links are not available here")
        self.commit()
        check = self.agent_cloud("codex")
        self.assertEqual(check["word"], "Won’t reach the cloud")
        self.assertIn("links outside", check["text"])

    def test_git_failure_or_timeout_is_unknown_not_a_verdict(self):
        self.project_skill(".agents/skills")
        self.commit()
        for failure in (mock.patch.object(backup_sync, "_trusted_git",
                                          side_effect=backup_sync.BackupSyncError("no")),
                        mock.patch.object(cloud_reach.subprocess, "run",
                                          side_effect=subprocess.TimeoutExpired("git", 5))):
            with failure:
                self.assertEqual(self.agent_cloud("codex")["word"], "Can’t tell")


@unittest.skipUnless(GIT, "needs git")
class TestCursorCloud(CloudCase):
    def test_personal_cursor_only_is_unknown_with_setting_and_fix(self):
        self.home_skill(".cursor/skills")
        check = self.agent_cloud("cursor")
        self.assertEqual((check["state"], check["word"]), ("unknown", "Can’t tell"))
        for text in ("Sync Skills for Cloud Agents", "Settings → Agents",
                     "automation runs", "can’t see that setting"):
            self.assertIn(text, check["text"])
        self.assertIn("Sync Skills for Cloud Agents", check["fix"])
        self.assertIn(".cursor/skills", check["fix"])

    def test_personal_agents_only_does_not_reach(self):
        self.home_skill(".agents/skills")
        check = self.agent_cloud("cursor")
        self.assertEqual((check["state"], check["word"]), ("info", "Won’t reach the cloud"))
        self.assertIn("~/.agents/skills", check["text"])
        self.assertIn("doesn’t copy", check["text"])
        self.assertIn(".cursor/skills", check["fix"])

    def test_both_personal_locations_stays_unknown(self):
        self.home_skill(".agents/skills")
        self.home_skill(".cursor/skills")
        check = self.agent_cloud("cursor")
        self.assertEqual(check["word"], "Can’t tell")
        self.assertIn("Sync Skills for Cloud Agents", check["text"])

    def test_project_copies_in_cursor_and_agents_reach_when_pushed(self):
        for rel, name in ((".cursor/skills", "cursor-skill"), (".agents/skills", "agents-skill")):
            self.project_skill(rel, name, document(name, "Does it. Use when testing."))
        self.commit()
        for name in ("cursor-skill", "agents-skill"):
            check = self.agent_cloud("cursor", skill=name)
            self.assertEqual((check["state"], check["word"]), ("info", "Not pushed yet"), name)
        (self.project / "marker").write_text("x\n", encoding="utf-8")
        self.commit(push=True)
        for name in ("cursor-skill", "agents-skill"):
            check = self.agent_cloud("cursor", skill=name)
            self.assertEqual((check["state"], check["word"]), ("ok", "Reaches the cloud"), name)
            self.assertIn("pushed version", check["text"])
            self.assertIsNone(check["fix"])

    def test_uncommitted_link_outside_and_unknown_git(self):
        self.project_skill(".cursor/skills")
        check = self.agent_cloud("cursor")
        self.assertEqual(check["word"], "Won’t reach the cloud")
        self.assertIn("isn’t committed", check["text"])
        self.git("init")
        check = self.agent_cloud("cursor")
        self.assertEqual((check["state"], check["word"]), ("unknown", "Can’t tell"))

    def test_personal_cursor_and_uncommitted_project_are_unknown(self):
        self.home_skill(".cursor/skills")
        (self.project / "README.md").write_text("x\n", encoding="utf-8")
        self.git("init")
        self.git("add", "README.md")
        self.git("commit", "-m", "first")
        self.project_skill(".cursor/skills")
        check = self.agent_cloud("cursor")
        self.assertEqual(check["word"], "Can’t tell")
        self.assertIn("isn’t committed and pushed yet", check["text"])

    def test_project_link_outside_the_repository_does_not_reach(self):
        target = write_skill(self.base / "elsewhere", "deploy", document("deploy", "x. Use when testing."))
        root = self.project / ".cursor/skills"
        root.mkdir(parents=True)
        try:
            (root / "deploy").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("links are not available here")
        self.commit()
        check = self.agent_cloud("cursor")
        self.assertEqual(check["word"], "Won’t reach the cloud")
        self.assertIn("links outside", check["text"])

    def test_git_failure_is_unknown_not_a_verdict(self):
        self.project_skill(".cursor/skills")
        self.commit()
        with mock.patch.object(backup_sync, "_trusted_git",
                               side_effect=backup_sync.BackupSyncError("no")):
            self.assertEqual(self.agent_cloud("cursor")["word"], "Can’t tell")


class TestUnknownChecksSources(CloudCase):
    def test_unknown_checks_use_the_consumer_source_for_cloud(self):
        from sneck import skill_checks
        for consumer, source in (("claude-code", cloud_reach.SOURCE),
                                 ("codex", cloud_reach.CODEX_SOURCE),
                                 ("cursor", cloud_reach.CURSOR_SOURCE)):
            rows = {row["id"]: row for row in skill_checks.unknown_checks(
                consumer, {"source": "https://example.invalid"}, "deploy", "Not read")}
            self.assertEqual(rows["cloud"]["state"], "unknown")
            self.assertEqual(rows["cloud"]["word"], "Unknown")
            self.assertEqual(rows["cloud"]["evidence"]["source_url"], source)
        for consumer in ("opencode", "gemini", "antigravity", "commandcode"):
            ids = [row["id"] for row in skill_checks.unknown_checks(
                consumer, {"source": "https://example.invalid"}, "deploy", "Not read")]
            self.assertNotIn("cloud", ids)


class TestPipeSafety(CloudCase):
    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_pipe_skill_file_never_blocks_codex_or_cursor_checks(self):
        for rel in (".agents/skills/deploy", ".cursor/skills/deploy"):
            folder = self.home / rel
            folder.mkdir(parents=True, exist_ok=True)
            os.mkfifo(folder / "SKILL.md")
        script = (
            "import sys; from pathlib import Path; from sneck import cloud_reach, hygiene; "
            "print(cloud_reach.describe_codex('deploy', [Path(sys.argv[1])], [])[1]); "
            "print(cloud_reach.describe_cursor('deploy', [Path(sys.argv[2])], [], [])[1]); "
            "report = hygiene.hygiene_report([], scope='all', home=sys.argv[3], project_root=sys.argv[4]); "
            "print(report['codex_cloud_reach']['state'], report['cursor_cloud_reach']['state'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", script,
             str(self.home / ".agents/skills/deploy"), str(self.home / ".cursor/skills/deploy"),
             str(self.home), str(self.project)],
            cwd=Path(cloud_reach.__file__).parent.parent, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "Won’t reach the cloud")
        self.assertEqual(lines[1], "Can’t tell")
        self.assertEqual(lines[2], "observed observed")


if __name__ == "__main__":
    unittest.main()
