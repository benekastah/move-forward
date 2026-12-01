"""The git plugin's panels, built as core builds the page."""

from datetime import timedelta

from conftest import (
    NOW,
    dashboard,
    iced,
    local_branch,
    local_snapshot,
    panel,
    pr,
    snapshot,
    stacks,
    stored,
    titles,
)
from legacy import save_json_snapshot

from move_forward import refresh, render, tags
from move_forward.db import Database
from move_forward.page import Badge
from move_forward.plugins.git.config import GitConfig
from move_forward.plugins.git.models import Worktree
from move_forward.plugins.git.repository import MIGRATIONS, LocalRepository
from move_forward.plugins.git_stack.models import StackBranch
from move_forward.registry import enabled

build = dashboard


def test_branches_are_published_with_their_checkout() -> None:
    config, db = stored(
        local=local_snapshot(branches=[local_branch("me/a", ahead=2, sha="c0ffee")])
    )
    graph, _ = refresh.stored_graph(db, enabled(config, db, NOW))
    branch = graph.get("git.branch", "/src/widgets\tme/a")
    assert branch is not None
    assert branch.attrs["repo_dir"] == "/src/widgets" and branch.attrs["ahead"] == 2
    assert branch.attrs["sha"] == "c0ffee"


def test_a_repo_is_published_with_how_far_back_commits_count() -> None:
    config, db = stored(local=local_snapshot())
    git = config.section("git", GitConfig)
    assert git is not None
    config = config.with_section("git", git.model_copy(update={"commit_history_days": 30}))
    graph, _ = refresh.stored_graph(db, enabled(config, db, NOW))
    [repo] = graph.of_kind("git.repo")
    assert repo.attrs["commit_history_days"] == 30  # what github's reviewer suggestions use


# Local


def test_local_work_shows_dirty_worktrees_and_unpushed_branches() -> None:
    local = local_snapshot(
        worktrees=[
            Worktree(path="/src/widgets", branch="me/APP-1-branch", modified=2, untracked=1),
            Worktree(path="/src/widgets2", branch="other", modified=0, untracked=0),
        ],
        branches=[
            local_branch("main"),
            local_branch("me/APP-1-branch", upstream="origin/me/APP-1-branch", ahead=3),
            local_branch("me/new", ahead_of_default=2),
            local_branch("me/iced", ahead_of_default=1),
            local_branch("me/synced", upstream="origin/me/synced"),
        ],
    )
    dashboard = build(
        github=snapshot(mine=[pr(1)]),
        local=local,
        iced_stacks=[iced("me/iced", "/src/widgets")],
    )
    items = {i.title: i for i in panel(dashboard, "git.local_work").items}
    both = "me/APP-1-branch: 2 modified, 1 untracked file, 3 unpushed commits"
    assert set(items) == {both, "me/new: 2 commits, never pushed"}  # me/iced is on ice: hidden
    assert items[both].url == pr(1).url
    assert items[both].badges == [Badge(text="uncommitted", tone="warn"), "has PR"]
    assert [
        (a.name, a.fields)
        for a in items[both].actions
        if a.name not in ("notes/todo_add", "notes/condition_add")
        and a.group != "Importance"
        and a.name not in (tags.TAG_ACTION, tags.UNTAG_ACTION)
    ] == [
        ("git/wip_commit", {"repo": "/src/widgets", "worktree": "/src/widgets"}),
        ("git/push_branch", {"repo": "/src/widgets", "branch": "me/APP-1-branch"}),
        ("notes/ice", {"repo": "/src/widgets", "branch": "me/APP-1-branch"}),
    ]
    assert [
        a.name
        for a in items["me/new: 2 commits, never pushed"].actions
        if a.group != "Importance" and a.name not in (tags.TAG_ACTION, tags.UNTAG_ACTION)
    ] == [
        "git/push_branch",
        "notes/ice",
    ]


def test_a_branch_behind_its_upstream_says_why_it_has_no_push_button() -> None:
    local = local_snapshot(
        branches=[
            local_branch("main"),
            local_branch("me/rebased", upstream="origin/me/rebased", ahead=2, behind=3),
        ]
    )
    [item] = panel(build(local=local), "git.local_work").items
    assert item.details == ["3 behind origin/me/rebased: a plain push would be rejected"]
    assert "git/push_branch" not in [a.name for a in item.actions]


def test_a_renamed_branch_keeps_its_pr_by_its_upstream_name_or_its_commit() -> None:
    old = pr(1, head="me/old-name", head_oid="abc")
    local = local_snapshot(
        branches=[
            local_branch("main"),
            local_branch("me/by-upstream", upstream="origin/me/old-name", ahead=1),
            local_branch("me/by-commit", sha="abc", ahead_of_default=1),
            local_branch("me/unrelated", sha="zzz", ahead_of_default=1),
        ]
    )
    items = {
        i.title: i
        for i in panel(build(github=snapshot(mine=[old]), local=local), "git.local_work").items
    }
    assert items["me/by-upstream: 1 unpushed commits"].url == old.url
    assert items["me/by-commit: 1 commits, never pushed"].badges == ["has PR"]
    assert items["me/unrelated: 1 commits, never pushed"].badges == ["no PR"]


MERGED_TIP = "a" * 40
"""The head commit `pr` gives a PR: what a branch whose PR merged points at."""


def test_cleanup_lists_merged_and_gone_branches() -> None:
    merged = pr(9, state="MERGED", merged_at=NOW - timedelta(days=1), head="me/done")
    local = local_snapshot(
        branches=[
            local_branch("me/done", upstream="origin/me/done", gone=True, sha=MERGED_TIP),
            local_branch("me/gone", upstream="origin/me/gone", gone=True, ahead_of_default=0),
            local_branch("me/live", upstream="origin/me/live"),
        ]
    )
    dashboard = build(github=snapshot(merged_recent=[merged]), local=local)
    cleanup = panel(dashboard, "git.cleanup")
    assert titles(dashboard, "git.cleanup") == [
        "me/done: PR merged 1d ago",
        "me/gone: upstream gone",
    ]
    assert [
        a.fields for item in cleanup.items for a in item.actions if a.name == "git/delete_branch"
    ] == [
        {"repo": "/src/widgets", "branch": "me/done", "sha": MERGED_TIP},
        {"repo": "/src/widgets", "branch": "me/gone", "sha": ""},
    ]
    assert cleanup.actions[0].name == "git/delete_branches"
    assert cleanup.actions[0].fields["targets"] == (
        f"/src/widgets\tme/done\t{MERGED_TIP}\n/src/widgets\tme/gone\t"
    )
    assert cleanup.actions[0].confirm is not None


def test_cleanup_of_a_merged_branch_can_be_put_on_ice_but_is_still_about_its_pr() -> None:
    merged = pr(9, state="MERGED", merged_at=NOW - timedelta(days=1), head="me/done")
    local = local_snapshot(branches=[local_branch("me/done", upstream="origin/me/done", gone=True)])
    dashboard = build(github=snapshot(merged_recent=[merged]), local=local)
    [item] = panel(dashboard, "git.cleanup").items
    assert [s.kind for s in item.subjects] == [
        "pull_request",
        "git.branch",
    ]  # the PR keys and anchors it
    assert "notes/ice" in [a.name for a in item.actions]
    delete, ice = (a for a in item.actions if a.name in {"git/delete_branch", "notes/ice"})
    assert (delete.group, ice.group) == ("Disposition", "Disposition")
    assert (delete.icon, ice.icon) == ("🗑️", "🧊")
    html = render.item_html(item)
    assert "title='Delete' aria-label='Delete'><span aria-hidden='true'>🗑️</span></button>" in html
    assert (
        "title='Put on ice' aria-label='Put on ice'><span aria-hidden='true'>🧊</span></button>"
        in html
    )


def test_branch_prefixes_limit_cleanup_and_local_work_to_my_branches() -> None:
    merged = pr(9, state="MERGED", merged_at=NOW - timedelta(days=1), head="theirs/merged-by-me")
    local = local_snapshot(
        branches=[
            local_branch("me/gone", upstream="origin/me/gone", gone=True),
            local_branch("theirs/gone", upstream="origin/theirs/gone", gone=True),
            local_branch("theirs/merged-by-me", upstream="origin/x", gone=True),
            local_branch("theirs/unpushed", ahead_of_default=3),
            local_branch("me/unpushed", ahead_of_default=3),
        ]
    )
    dashboard = build(
        github=snapshot(merged_recent=[merged]), local=local, my_branch_prefixes=["me/"]
    )
    assert sorted(titles(dashboard, "git.cleanup")) == [
        "me/gone: upstream gone",
        "theirs/merged-by-me: PR merged 1d ago",
    ]
    assert titles(dashboard, "git.local_work") == ["me/unpushed: 3 commits, never pushed"]


def test_a_branch_iced_in_another_repo_is_not_iced_here() -> None:
    local = local_snapshot(branches=[local_branch("main"), local_branch("me/x", ahead=1)])
    elsewhere = iced("me/x", "/src/other")
    [item] = panel(build(local=local, iced_stacks=[elsewhere]), "git.local_work").items
    assert "iced" not in item.badges
    assert "notes/ice" in [a.name for a in item.actions]


def test_git_offers_to_delete_iced_branches_on_the_on_ice_item_only() -> None:
    local = local_snapshot(branches=[local_branch("main"), local_branch("me/x", ahead=1)])
    built = build(local=local, iced_stacks=[iced("me/x"), iced("me/gone")])
    on_ice = {item.title: item for item in panel(built, "notes.iced").items}
    [delete] = [a for a in on_ice["me/x"].actions if a.name == "git/delete_together"]
    assert delete.fields == {"targets": "/src/widgets\tme/x"} and delete.confirm
    # A branch git no longer has can't be deleted again, but can be restored.
    assert [a.name for a in on_ice["me/gone"].actions if a.group != "Importance"] == [
        "notes/thaw",
        "notes/ice_note",
        "git/restore_together",
    ]
    assert panel(built, "git.local_work").items == []  # me/x is on ice: hidden


def test_git_keeps_its_snapshot_in_its_tables() -> None:
    first = local_snapshot(
        worktrees=[Worktree(path="/src/widgets", branch=None, modified=1, untracked=2)],
        branches=[
            local_branch("main", sha="a" * 40, upstream="origin/main"),
            local_branch("me/x", ahead=2, gone=True, ahead_of_default=3),
        ],
        my_dirs=["api", "web"],
    )
    db = Database(":memory:")
    save_json_snapshot(db, "git", first)
    db.migrate("git", MIGRATIONS)
    repo = LocalRepository(db)
    assert repo.load() == first
    second = local_snapshot(dir="/src/other", github_repo=None)
    repo.save(second)
    assert repo.load() == second
    assert db.query("SELECT * FROM git_branches") == []  # gone with their repo


def test_a_merged_branch_is_available_in_cleanup_but_not_act_now() -> None:
    merged = pr(9, state="MERGED", merged_at=NOW - timedelta(days=1), head="me/done")
    local = local_snapshot(
        branches=[local_branch("me/done", upstream="origin/me/done", sha=MERGED_TIP)]
    )
    built = build(github=snapshot(merged_recent=[merged]), local=local)
    assert built.act_now() == []
    [item] = panel(built, "git.cleanup").items
    assert item.title == "me/done: PR merged 1d ago"
    assert any(a.name == "git/delete_branch" and a.confirm for a in item.actions)


def test_reopening_a_stack_whose_branches_are_gone_asks_first() -> None:
    local = local_snapshot(branches=[local_branch("main"), local_branch("me/x", ahead=1)])
    built = build(local=local, iced_stacks=[iced("me/x"), iced("me/gone")])
    reopen = {
        item.title: next(a for a in item.actions if a.name == "notes/thaw")
        for item in panel(built, "notes.iced").items
    }
    assert reopen["me/x"].confirm is None
    assert (
        reopen["me/gone"].confirm is not None
        and "me/gone no longer exist" in reopen["me/gone"].confirm
    )


def test_a_branch_is_mine_by_my_commits_a_pr_of_mine_or_its_prefix() -> None:
    def work(prefixes: list[str]) -> list[str]:
        local = local_snapshot(
            branches=[
                local_branch("main"),
                local_branch("fix-x", ahead_of_default=2, my_commits=1),  # my commits
                local_branch("review-9", ahead_of_default=3, my_commits=0),  # someone else's
                local_branch("me/old", ahead_of_default=1, my_commits=0),  # my prefix
                local_branch("ancient", ahead_of_default=1),  # too old to count
            ]
        )
        built = build(local=local, my_branch_prefixes=prefixes)
        return sorted(i.title.split(":")[0] for i in panel(built, "git.local_work").items)

    assert work(["me/"]) == ["fix-x", "me/old"]
    assert work([]) == ["ancient", "fix-x"]  # without prefixes, uncounted branches still count


def test_a_branch_git_stack_tracks_shows_its_unpushed_work() -> None:
    """Too old for its commits to count and without my prefix, it's still my stack's."""
    local = local_snapshot(
        branches=[
            local_branch("main"),
            local_branch("ancient", ahead_of_default=1),
            local_branch("ancient-stacked", ahead_of_default=1),
        ]
    )
    built = build(
        local=local,
        stacks=stacks(StackBranch(name="ancient-stacked", parent="main")),
        my_branch_prefixes=["me/"],
    )
    assert titles(built, "git.local_work") == ["ancient-stacked: 1 commits, never pushed"]


def test_cleanup_leaves_branches_git_stack_saw_merge_to_its_clean() -> None:
    merged = [
        pr(n, state="MERGED", merged_at=NOW - timedelta(days=1), head=f"me/{n}") for n in (1, 2)
    ]
    built = build(
        github=snapshot(merged_recent=merged),
        local=local_snapshot(branches=[local_branch("me/1"), local_branch("me/2")]),
        stacks=stacks(
            StackBranch(name="me/1", parent="main", status="merged"),
            StackBranch(name="me/2", parent="main", status="needs-restack"),
        ),
    )
    assert titles(built, "git.cleanup") == ["me/2: PR merged 1d ago"]
    assert titles(built, "git_stack.stacks") == ["me/1: merged", "me/2: needs-restack"]


def test_a_checkout_of_a_pr_that_moved_on_github_is_shown_without_fetching() -> None:
    reviewing = pr(7, author="alice", head="alice/feature", head_oid="b" * 40)
    mine = pr(8, head="me/APP-8-fix", head_oid="c" * 40)
    tracked = {"upstream": "origin/x", "ahead": 0}
    built = dashboard(
        github=snapshot(mine=[mine], direct_requests=[reviewing]),
        local=local_snapshot(
            branches=[
                local_branch("alice/feature", sha="a" * 40, **tracked),  # alice pushed since
                local_branch("me/APP-8-fix", sha="c" * 40, **tracked),  # up to date
                local_branch("me/APP-8-fix-2", sha="d" * 40, **tracked),  # no PR
            ]
        ),
    )
    items = panel(built, "git.local_work").items
    assert [i.title for i in items] == ["alice/feature: PR #7 moved on GitHub; pull it"]
    assert items[0].badges == ["behind GitHub"] and items[0].url == reviewing.url
    [pull] = [a for a in items[0].actions if a.name == "git/pull_branch"]
    assert pull.label == "Pull" and pull.fields["branch"] == "alice/feature"
    unpushed = dashboard(  # with commits of its own to push, it's unpushed work instead
        github=snapshot(mine=[mine.model_copy(update={"head_oid": "e" * 40})]),
        local=local_snapshot(
            branches=[local_branch("me/APP-8-fix", sha="c" * 40, upstream="origin/x", ahead=1)]
        ),
    )
    assert titles(unpushed, "git.local_work") == ["me/APP-8-fix: 1 unpushed commits"]


def test_a_gone_branch_keeps_its_subject_and_delete_in_cleanup() -> None:
    local = local_snapshot(
        branches=[local_branch("me/gone", upstream="origin/me/gone", gone=True, ahead_of_default=0)]
    )
    dashboard = build(github=snapshot(), local=local)
    [item] = panel(dashboard, "git.cleanup").items
    assert item.subjects[0].kind == "git.branch"
    assert any(a.name == "git/delete_branch" and a.confirm for a in item.actions)
    assert dashboard.act_now() == []


def test_a_branch_with_work_not_merged_is_listed_to_check_not_to_delete_with_the_rest() -> None:
    merged = pr(9, state="MERGED", merged_at=NOW - timedelta(days=1), head="me/done")
    mine = pr(3, state="MERGED", merged_at=NOW - timedelta(days=1), head="main")  # my fork's
    local = local_snapshot(
        branches=[
            local_branch("main"),
            local_branch("me/done", upstream="origin/me/done", sha="b" * 40),  # committed since
            local_branch("me/gone", upstream="origin/me/gone", gone=True, ahead_of_default=2),
            local_branch("me/unknown", upstream="origin/me/unknown", gone=True),
        ]
    )
    dashboard = build(github=snapshot(merged_recent=[merged, mine]), local=local)
    cleanup = panel(dashboard, "git.cleanup")
    assert [(i.title, i.badges) for i in cleanup.items] == [
        ("me/done: PR merged 1d ago", ["check first"]),
        ("me/gone: upstream gone", ["check first"]),
        ("me/unknown: upstream gone", ["check first"]),
    ]
    assert "another commit than the one that merged" in (cleanup.items[0].subtitle or "")
    confirms = [
        a.confirm for i in cleanup.items for a in i.actions if a.name == "git/delete_branch"
    ]
    assert all(c and "lost with it" in c for c in confirms)
    assert "2 of its commits aren't on main" in (confirms[1] or "")
    assert cleanup.actions == []  # Delete all takes only what's safe to lose
    assert all(i.deferred for i in cleanup.items)
    assert dashboard.act_now() == []  # nothing in Cleanup is a quick delete here
