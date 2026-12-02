import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from db.git_metadata_prototype import (
    GitMetadataConflict,
    GitMetadataError,
    GitMetadataRepository,
)


class GitMetadataPrototypeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which("git") is None:
            raise unittest.SkipTest("Git is required for metadata prototype tests")

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.remote = self.root / "metadata.git"
        self.seed = self.root / "seed"
        self.clients = [self.root / f"client-{index}" for index in range(1, 4)]
        self.asset = self.root / "network-share" / "asset.blend"
        self.asset.parent.mkdir()
        self.asset.write_bytes(b"untouched blender asset")

        base_structure = {
            "scenes": [],
            "characters": [],
            "props": [],
            "status": "Not Started",
            "project_code": "PR",
        }
        proposed_structure = {
            **base_structure,
            "status": "Active",
        }
        self._git(self.root, "init", "--bare", self.remote)
        self._git(self.root, "init", self.seed)
        self._git(self.seed, "config", "user.name", "Fossa Test")
        self._git(self.seed, "config", "user.email", "fossa-test@example.invalid")
        self._git(self.seed, "remote", "add", "origin", self.remote)
        (self.seed / "metadata.json").write_text(
            json.dumps(
                {
                    "artists": {},
                    "projects": {
                        "project-1": {
                            "structure": base_structure,
                            "pending_change": {
                                "request_id": "request-1",
                                "requester": "requester",
                                "status": "pending",
                                "base_structure": base_structure,
                                "proposed_structure": proposed_structure,
                                "approvals": ["reviewer-zero"],
                                "required_approvals": 3,
                            },
                            "change_history": [],
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        self._git(self.seed, "add", "metadata.json")
        self._git(self.seed, "commit", "-m", "Initialize metadata")
        self._git(self.seed, "branch", "-M", "main")
        self._git(self.seed, "push", "--set-upstream", "origin", "main")
        self._git(
            self.root,
            "--git-dir",
            self.remote,
            "symbolic-ref",
            "HEAD",
            "refs/heads/main",
        )

        self.repositories = []
        for index, client_path in enumerate(self.clients, start=1):
            self.repositories.append(
                GitMetadataRepository.clone(
                    self.remote,
                    client_path,
                    f"artist-{index}",
                    f"artist-{index}@example.invalid",
                )
            )

    def tearDown(self):
        self.temporary_directory.cleanup()

    @staticmethod
    def _git(cwd, *arguments):
        result = subprocess.run(
            ["git", *map(str, arguments)],
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise AssertionError(
                f"Git command failed: {' '.join(map(str, arguments))}\n"
                f"{result.stderr}"
            )
        return result.stdout.strip()

    def test_three_clients_commit_independent_metadata_updates(self):
        for index, repository in enumerate(self.repositories, start=1):
            repository.transact(
                f"edit-{index}",
                lambda state, index=index: state.setdefault("edits", []).append(
                    f"artist-{index}"
                ),
            )

        state = self.repositories[2].read()
        self.assertEqual(
            state["edits"],
            ["artist-1", "artist-2", "artist-3"],
        )

    def test_connect_clones_or_reuses_only_the_requested_remote(self):
        connected = GitMetadataRepository.connect(
            self.remote,
            self.root / "connected-client",
            "connected artist",
            "connected@example.invalid",
        )
        self.assertIn("project-1", connected.read()["projects"])

        reopened = GitMetadataRepository.connect(
            self.remote,
            connected.working_tree,
            "connected artist",
            "connected@example.invalid",
        )
        self.assertEqual(reopened.working_tree, connected.working_tree)

        with self.assertRaisesRegex(GitMetadataError, "different remote"):
            GitMetadataRepository.connect(
                self.root / "another-remote.git",
                connected.working_tree,
                "connected artist",
                "connected@example.invalid",
            )

    def test_concurrent_checkout_replays_and_rejects_loser(self):
        first, second, observer = self.repositories
        original_push = first._push

        def push_after_second_checkout():
            second.transact_checkout(
                "checkout-second",
                "artist-2",
                r"\\share\project\asset.blend",
            )
            return original_push()

        first._push = push_after_second_checkout
        with self.assertRaises(GitMetadataConflict):
            first.transact_checkout(
                "checkout-first",
                "artist-1",
                r"\\share\project\asset.blend",
            )

        artists = observer.read()["artists"]
        self.assertEqual(
            artists["artist-2"]["current_file"],
            r"\\share\project\asset.blend",
        )
        self.assertNotIn("artist-1", artists)

    def test_checkout_records_recent_open_timestamp(self):
        repository = self.repositories[0]
        filepath = r"\\share\project\asset.blend"

        repository.transact_checkout(
            "checkout-with-open-time",
            "artist-1",
            filepath,
        )

        artist = repository.read()["artists"]["artist-1"]
        self.assertIn(filepath, artist["recent_files"])
        self.assertRegex(
            artist["recent_file_opened_at"][filepath],
            r"^\d{4}-\d{2}-\d{2}T",
        )

    def test_crashed_checkout_release_is_targeted_and_audited(self):
        repository, _second, observer = self.repositories
        filepath = r"\\share\project\asset.blend"
        repository.transact_checkout(
            "checkout-before-crash",
            "artist-1",
            filepath,
        )

        repository.transact_release_crashed_checkout(
            "release-crashed-checkout",
            "artist-1",
            filepath,
            "artist-2",
        )

        state = observer.read()
        self.assertEqual(state["artists"]["artist-1"]["current_file"], "")
        self.assertFalse(state["artists"]["artist-1"]["blender_open"])
        self.assertEqual(
            state["checkout_releases"][-1]["reason"],
            "crashed_blender",
        )
        self.assertEqual(
            state["checkout_releases"][-1]["released_by"],
            "artist-2",
        )
        self.assertTrue(state["checkout_releases"][-1]["released_at"])
        with self.assertRaises(GitMetadataConflict):
            repository.transact_release_crashed_checkout(
                "release-stale-checkout",
                "artist-1",
                filepath,
                "artist-2",
            )

    def test_increment_moves_checkout_and_records_metadata_without_touching_assets(self):
        repository, _second, observer = self.repositories
        source = r"\\share\project\asset_01.blend"
        target = r"\\share\project\asset_02.blend"
        repository.transact_checkout("increment-checkout", "artist-1", source)
        repository.transact_increment(
            "increment-operation",
            "artist-1",
            source,
            target,
            checklist={"approved": True},
            notes="saved by Blender",
        )

        state = observer.read()
        self.assertEqual(state["artists"]["artist-1"]["current_file"], target)
        self.assertEqual(state["files"][target]["increment"], {
            "from": source,
            "to": target,
        })
        self.assertTrue(state["files"][target]["checklist"]["approved"])
        self.assertEqual(state["files"][target]["notes"], "saved by Blender")

        third_version = r"\\share\project\asset_03.blend"
        repository.transact_increment(
            "increment-operation-second",
            "artist-1",
            target,
            third_version,
            checklist={"approved": True},
            notes="saved again by Blender",
        )
        state = observer.read()
        self.assertEqual(
            state["artists"]["artist-1"]["current_file"],
            third_version,
        )
        self.assertEqual(
            state["files"][third_version]["increment"],
            {"from": target, "to": third_version},
        )
        repository.transact_checkin(
            "increment-checkin-third-version",
            "artist-1",
            third_version,
        )
        self.assertEqual(observer.read()["artists"]["artist-1"]["current_file"], "")
        self.assertEqual(self.asset.read_bytes(), b"untouched blender asset")

    def test_register_missing_incrementals_preserves_checkout_and_allows_any_version(self):
        repository, _second, observer = self.repositories
        source = r"\\share\project\asset_wip_01.blend"
        second = r"\\share\project\asset_wip_02.blend"
        third = r"\\share\project\asset_wip_03.blend"
        repository.transact_checkout(
            "missing-incremental-source-checkout",
            "artist-1",
            source,
            initial_metadata={
                "action": "Work on a prop",
                "checklist": {"Ready": False},
                "notes": "Keep the review notes",
            },
        )
        added = repository.transact_register_missing_incrementals(
            "register-missing-incrementals",
            [
                {
                    "filepath": second,
                    "metadata": {
                        "action": "Work on a prop",
                        "status": "wip",
                        "increment": {"from": source, "to": second},
                    },
                },
                {
                    "filepath": third,
                    "metadata": {
                        "action": "Work on a prop",
                        "status": "wip",
                        "increment": {"from": second, "to": third},
                    },
                },
            ],
        )

        state = observer.read()
        self.assertEqual(added, 2)
        self.assertEqual(state["artists"]["artist-1"]["current_file"], source)
        self.assertEqual(state["files"][second]["increment"]["from"], source)
        self.assertEqual(state["files"][third]["increment"]["from"], second)
        repository.transact_checkin(
            "missing-incremental-source-checkin",
            "artist-1",
            source,
        )
        repository.transact_checkout(
            "missing-incremental-second-checkout",
            "artist-2",
            second,
        )
        repository.transact_checkout(
            "missing-incremental-third-checkout",
            "artist-3",
            third,
        )
        state = observer.read()
        self.assertEqual(state["artists"]["artist-2"]["current_file"], second)
        self.assertEqual(state["artists"]["artist-3"]["current_file"], third)

    def test_ssot_copy_requires_two_distinct_approvals_and_keeps_wip(self):
        repository, _second, observer = self.repositories
        source = r"\\share\project\AB_CharModel_Hero_wip_01.blend"
        repository.transact_checkout("ssot-checkout", "artist-1", source)
        repository.transact_update_file_metadata(
            "ssot-checklist",
            "artist-1",
            source,
            checklist={"Ready": True},
            notes="approved notes",
        )
        repository.transact_request_ssot_unlock(
            "ssot-request",
            "artist-1",
            source,
        )

        first_approval = repository.transact_approve_ssot_unlock(
            "ssot-approval-one",
            source,
            "artist-2",
        )
        self.assertEqual(first_approval["approval_count"], 1)
        self.assertIsNone(first_approval["promotion"])
        with self.assertRaises(GitMetadataConflict):
            repository.transact_approve_ssot_unlock(
                "ssot-duplicate-approval",
                source,
                "artist-2",
            )
        second_approval = repository.transact_approve_ssot_unlock(
            "ssot-approval-two",
            source,
            "artist-3",
        )
        promotion = second_approval["promotion"]
        self.assertEqual(
            promotion["target_filepath"],
            r"\\share\project\AB_CharModel_Hero_ssot_01.blend",
        )
        self.assertEqual(promotion["approved_by"], "artist-3")

        repository.transact_complete_ssot_copy(
            "ssot-copy-complete",
            source,
            promotion["target_filepath"],
            promotion["promotion_id"],
        )

        state = observer.read()
        self.assertNotEqual(
            state["files"][source].get("status", "wip"),
            "ssot",
        )
        self.assertTrue(state["files"][source]["unlock_ssot_ready"])
        self.assertEqual(
            state["files"][promotion["target_filepath"]]["status"],
            "ssot",
        )
        self.assertEqual(
            state["files"][promotion["target_filepath"]]["notes"],
            "approved notes",
        )
        self.assertEqual(
            state["ssot_promotions"][-1]["approved_by"],
            "artist-3",
        )

    def test_ssot_unlock_requires_complete_checklist_and_rejects_self_vote(self):
        repository = self.repositories[0]
        source = r"\\share\project\asset_wip_01.blend"
        repository.transact_checkout("ssot-incomplete-checkout", "artist-1", source)
        repository.transact_update_file_metadata(
            "ssot-incomplete-checklist",
            "artist-1",
            source,
            checklist={"Ready": False},
        )
        with self.assertRaisesRegex(GitMetadataConflict, "checklist must be complete"):
            repository.transact_request_ssot_unlock(
                "ssot-incomplete-request",
                "artist-1",
                source,
            )
        repository.transact_update_file_metadata(
            "ssot-complete-checklist",
            "artist-1",
            source,
            checklist={"Ready": True},
        )
        repository.transact_request_ssot_unlock(
            "ssot-complete-request",
            "artist-1",
            source,
        )
        with self.assertRaisesRegex(GitMetadataConflict, "cannot approve their own"):
            repository.transact_approve_ssot_unlock(
                "ssot-self-approval",
                source,
                "artist-1",
            )
        repository.transact_reject_ssot_unlock(
            "ssot-rejection",
            source,
            "artist-2",
        )
        metadata = repository.read()["files"][source]
        self.assertFalse(metadata["unlock_requested"])
        self.assertEqual(
            metadata["ssot_unlock_history"][-1]["status"],
            "rejected",
        )
        self.assertEqual(
            metadata["ssot_unlock_history"][-1]["rejections"],
            ["artist-2"],
        )

    def test_ssot_request_is_allowed_after_checkin_but_not_during_another_checkout(self):
        repository = self.repositories[0]
        completed_file = r"\\share\project\completed_wip_01.blend"
        repository.transact_checkout(
            "ssot-completed-checkout",
            "artist-1",
            completed_file,
            initial_metadata={"checklist": {"Ready": True}},
        )
        repository.transact_checkin(
            "ssot-completed-checkin",
            "artist-1",
            completed_file,
        )

        repository.transact_request_ssot_unlock(
            "ssot-request-after-checkin",
            "artist-2",
            completed_file,
        )
        self.assertEqual(
            repository.read()["files"][completed_file]["unlock_requested_by"],
            "artist-2",
        )

        active_file = r"\\share\project\active_wip_01.blend"
        repository.transact_checkout(
            "ssot-active-checkout",
            "artist-3",
            active_file,
            initial_metadata={"checklist": {"Ready": True}},
        )
        with self.assertRaisesRegex(
            GitMetadataConflict,
            "Another artist currently has this Blender file checked out",
        ):
            repository.transact_request_ssot_unlock(
                "ssot-request-during-other-checkout",
                "artist-2",
                active_file,
            )

    def test_concurrent_approvals_replay_and_retain_both_reviewers(self):
        first, second, observer = self.repositories
        original_push = first._push

        def push_after_second_approval():
            second.transact_approval(
                "approve-second",
                "project-1",
                "reviewer-two",
                required_approvals=3,
            )
            return original_push()

        first._push = push_after_second_approval
        first.transact_approval(
            "approve-first",
            "project-1",
            "reviewer-one",
            required_approvals=3,
        )

        project = observer.read()["projects"]["project-1"]
        request = project["change_history"][-1]
        self.assertEqual(
            request["approvals"],
            ["reviewer-zero", "reviewer-two", "reviewer-one"],
        )
        self.assertEqual(request["status"], "approved")
        self.assertTrue(request["decided_at"])
        self.assertIsNone(project["pending_change"])
        self.assertEqual(
            project["structure"]["status"],
            "Active",
        )

    def test_rejection_wins_over_stale_concurrent_approval(self):
        first, second, observer = self.repositories
        original_push = first._push

        def push_after_second_rejection():
            second.transact_rejection(
                "reject-second",
                "project-1",
                "reviewer-two",
            )
            return original_push()

        first._push = push_after_second_rejection
        with self.assertRaises(GitMetadataConflict):
            first.transact_approval(
                "approve-first",
                "project-1",
                "reviewer-one",
                required_approvals=3,
            )

        project = observer.read()["projects"]["project-1"]
        request = project["change_history"][-1]
        self.assertEqual(request["status"], "rejected")
        self.assertEqual(request["approvals"], ["reviewer-zero"])
        self.assertEqual(request["rejections"], ["reviewer-two"])
        self.assertTrue(request["decided_at"])
        self.assertIsNone(project["pending_change"])
        self.assertEqual(
            project["structure"]["status"],
            "Not Started",
        )
        base = project["structure"]
        observer.transact_submit_project_change(
            "submit-after-rejection",
            "project-1",
            "request-after-rejection",
            "artist-next",
            base,
            {**base, "status": "Active"},
        )
        project = observer.read()["projects"]["project-1"]
        self.assertEqual(len(project["change_history"]), 1)
        self.assertEqual(
            project["change_history"][0]["status"],
            "rejected",
        )
        self.assertTrue(project["pending_change"]["requested_at"])

    def test_project_creation_edit_and_approval_across_three_clients(self):
        creator, reviewer_one, reviewer_two = self.repositories
        initial = {
            "scenes": [],
            "characters": [],
            "props": [],
            "status": "Not Started",
            "project_code": "AB",
            "script_path": "",
            "storyboard_path": "",
        }
        proposal = {
            **initial,
            "scenes": [
                {
                    "name": "01",
                    "subtitle": "Opening",
                    "shots": ["01", "02A"],
                    "settings": ["Kitchen"],
                }
            ],
            "script_path": r"\\share\New Project\script.pdf",
            "storyboard_path": r"\\share\New Project\storyboard.fadein",
        }
        creator.transact_create_project(
            "create-project",
            "new-project",
            "New Project",
            r"\\share\New Project",
            initial,
        )
        creator.transact_submit_project_change(
            "submit-project-edit",
            "new-project",
            "change-1",
            "artist-1",
            initial,
            proposal,
            required_approvals=2,
        )

        reviewer_one.transact_approval(
            "project-approval-one",
            "new-project",
            "artist-2",
        )
        project = creator.read()["projects"]["new-project"]
        self.assertEqual(project["structure"]["script_path"], "")
        self.assertEqual(
            project["pending_change"]["approvals"],
            ["artist-2"],
        )
        reviewer_two.transact_approval(
            "project-approval-two",
            "new-project",
            "artist-3",
        )

        project = creator.read()["projects"]["new-project"]
        self.assertEqual(project["structure"], proposal)
        self.assertIsNone(project["pending_change"])
        self.assertEqual(project["change_history"][-1]["status"], "approved")
        self.assertTrue(project["change_history"][-1]["requested_at"])
        self.assertTrue(project["change_history"][-1]["decided_at"])
        self.assertEqual(
            project["change_history"][-1]["approvals"],
            ["artist-2", "artist-3"],
        )

    def test_competing_project_edit_submission_rejects_stale_request(self):
        first, second, observer = self.repositories
        project_id = "competing-project"
        base = observer.read()["projects"]["project-1"]["structure"]
        first.transact_create_project(
            "create-competing-project",
            project_id,
            "Competing Project",
            r"\\share\Competing Project",
            base,
        )
        first_proposal = {**base, "status": "Active"}
        second_proposal = {**base, "status": "Completed"}
        first.transact_submit_project_change(
            "first-project-edit",
            project_id,
            "request-first",
            "artist-1",
            base,
            first_proposal,
        )
        with self.assertRaises(GitMetadataConflict):
            second.transact_submit_project_change(
                "second-project-edit",
                project_id,
                "request-second",
                "artist-2",
                base,
                second_proposal,
            )

        project = observer.read()["projects"][project_id]
        self.assertEqual(
            project["pending_change"]["request_id"],
            "request-first",
        )

    def test_file_metadata_persists_until_owner_checks_in(self):
        first, second, observer = self.repositories
        filepath = r"\\share\project\asset.blend"
        first.transact_checkout("checkout-file", "artist-1", filepath)
        first.transact_update_file_metadata(
            "update-file-metadata",
            "artist-1",
            filepath,
            checklist={"modeled": True},
            notes="ready for review",
            increment={"from": "_01", "to": "_02"},
        )

        with self.assertRaises(GitMetadataConflict):
            second.transact_update_file_metadata(
                "unauthorized-update",
                "artist-2",
                filepath,
                notes="not the checkout owner",
            )

        first.transact_checkin(
            "checkin-file",
            "artist-1",
            filepath,
            notes="checked in",
        )
        state = observer.read()
        self.assertEqual(state["artists"]["artist-1"]["current_file"], "")
        self.assertFalse(state["artists"]["artist-1"]["blender_open"])
        self.assertEqual(
            state["files"][filepath],
            {
                "checklist": {"modeled": True},
                "increment": {"from": "_01", "to": "_02"},
                "last_checked_in_by": "artist-1",
                "notes": "checked in",
            },
        )
        self.assertEqual(self.asset.read_bytes(), b"untouched blender asset")

        second.transact_checkout("checkout-after-checkin", "artist-2", filepath)
        second.transact_checkin("checkin-after-checkin", "artist-2", filepath)

    def test_operation_id_is_idempotent(self):
        repository = self.repositories[0]

        def record_first_value(state):
            state["value"] = "first"
            return "applied"

        self.assertEqual(
            repository.transact("same-operation", record_first_value),
            "applied",
        )
        repository.transact(
            "later-operation",
            lambda state: state.update(value="later"),
        )
        self.assertEqual(
            repository.transact(
                "same-operation",
                lambda state: state.update(value="duplicate"),
            ),
            "applied",
        )
        state = self.repositories[2].read()
        self.assertEqual(state["value"], "later")
        self.assertNotIn("_applied_operations", state)

    def test_lost_push_acknowledgement_is_resolved_from_commit_receipt(self):
        repository, _second, observer = self.repositories
        original_push = repository._push
        push_count = 0

        def lose_successful_acknowledgement():
            nonlocal push_count
            push_count += 1
            result = original_push()
            if result.returncode == 0:
                return subprocess.CompletedProcess(
                    args=result.args,
                    returncode=1,
                    stdout="",
                    stderr="simulated lost acknowledgement",
                )
            return result

        repository._push = lose_successful_acknowledgement
        self.assertEqual(
            repository.transact(
                "ambiguous-operation",
                lambda state: state.update(ambiguous=True) or "committed",
            ),
            "committed",
        )
        self.assertEqual(push_count, 1)
        self.assertTrue(observer.read()["ambiguous"])
        self.assertEqual(
            self._git(repository.working_tree, "rev-list", "--count", "origin/main"),
            "2",
        )

    def test_dirty_local_worktree_is_not_reset_or_overwritten(self):
        repository = self.repositories[0]
        local_file = repository.working_tree / "manual-change.txt"
        local_file.write_text("preserve this", encoding="utf-8")

        with self.assertRaises(GitMetadataError):
            repository.transact(
                "must-not-reset",
                lambda state: state.update(unexpected=True),
            )

        self.assertEqual(local_file.read_text(encoding="utf-8"), "preserve this")

    def test_push_failure_without_remote_advance_is_not_reported_as_success(self):
        repository, _second, observer = self.repositories

        def failed_push():
            return subprocess.CompletedProcess(
                args=["git", "push"],
                returncode=1,
                stdout="",
                stderr="simulated push failure",
            )

        repository._push = failed_push
        with self.assertRaisesRegex(
            GitMetadataError,
            "push failed without a remote update",
        ):
            repository.transact(
                "failed-push",
                lambda state: state.update(should_not_commit=True),
            )

        self.assertNotIn("should_not_commit", observer.read())

    def test_metadata_path_cannot_escape_repository(self):
        with self.assertRaises(ValueError):
            GitMetadataRepository(
                self.clients[0],
                "artist",
                "artist@example.invalid",
                metadata_path="../outside.json",
            )

    def test_retry_limit_is_enforced_after_repeated_remote_advances(self):
        first, second, _observer = self.repositories
        first.max_retries = 2
        original_push = first._push
        push_count = 0
        mutation_count = 0

        def advance_remote_before_push():
            nonlocal push_count
            push_count += 1
            second.transact(
                f"advance-{push_count}",
                lambda state: state.setdefault("remote_advances", []).append(
                    push_count
                ),
            )
            return original_push()

        def mutation(state):
            nonlocal mutation_count
            mutation_count += 1
            state["should_not_commit"] = True

        first._push = advance_remote_before_push
        with self.assertRaises(GitMetadataConflict):
            first.transact("bounded-operation", mutation)

        self.assertEqual(push_count, 2)
        self.assertEqual(mutation_count, 2)
        final_state = second.read()
        self.assertEqual(final_state["remote_advances"], [1, 2])
        self.assertNotIn("should_not_commit", final_state)

    def test_unavailable_remote_fails_closed_and_asset_is_untouched(self):
        repository = self.repositories[0]
        original_asset = self.asset.read_bytes()
        self._git(
            repository.working_tree,
            "remote",
            "set-url",
            "origin",
            self.root / "missing-remote.git",
        )

        with self.assertRaises(GitMetadataError):
            repository.transact_checkout(
                "offline-checkout",
                "artist-1",
                str(self.asset),
            )

        self.assertEqual(self.asset.read_bytes(), original_asset)
        tree_entries = self._git(
            self.seed,
            "ls-tree",
            "-r",
            "--name-only",
            "origin/main",
        )
        self.assertEqual(tree_entries, "metadata.json")
        remote_state = json.loads(
                self._git(self.seed, "show", "origin/main:metadata.json")
        )
        self.assertNotIn("artist-1", remote_state["artists"])

    def test_clone_rejects_embedded_credentials_before_creating_local_copy(self):
        destination = self.root / "credentialed-clone"
        with self.assertRaises(ValueError):
            GitMetadataRepository.clone(
                "https://user:dummy@example.invalid/metadata.git",
                destination,
                "artist",
                "artist@example.invalid",
            )
        self.assertFalse(destination.exists())

    def test_existing_repository_without_metadata_is_preserved_and_initialized(self):
        remote = self.root / "existing-project.git"
        seed = self.root / "existing-project"
        client = self.root / "existing-project-client"
        self._git(self.root, "init", "--bare", remote)
        self._git(self.root, "init", seed)
        self._git(seed, "config", "user.name", "Fossa Test")
        self._git(seed, "config", "user.email", "fossa-test@example.invalid")
        (seed / "README.md").write_text("Existing repository", encoding="utf-8")
        self._git(seed, "add", "README.md")
        self._git(seed, "commit", "-m", "Existing project files")
        self._git(seed, "branch", "-M", "main")
        self._git(seed, "remote", "add", "origin", remote)
        self._git(seed, "push", "--set-upstream", "origin", "main")
        self._git(
            self.root,
            "--git-dir",
            remote,
            "symbolic-ref",
            "HEAD",
            "refs/heads/main",
        )

        repository = GitMetadataRepository.clone(
            remote,
            client,
            "artist",
            "artist@example.invalid",
        )
        self.assertEqual(repository.read()["projects"], {})
        repository.transact(
            "initialize-metadata",
            lambda state: state.update(initialized=True),
        )

        remote_head = repository._fetch()
        tree_entries = self._git(
            repository.working_tree,
            "ls-tree",
            "-r",
            "--name-only",
            remote_head,
        ).splitlines()
        self.assertEqual(tree_entries, ["README.md", "metadata.json"])
        self.assertTrue((client / "README.md").exists())


if __name__ == "__main__":
    unittest.main()
