from __future__ import annotations

from dataclasses import dataclass

from assistant_tools.tg.commands import local_dialog_matches


@dataclass(frozen=True, slots=True)
class FakeEntity:
    id: int
    title: str
    username: str | None = None
    broadcast: bool = True


@dataclass(frozen=True, slots=True)
class FakeDialog:
    entity: FakeEntity


def test_local_dialog_title_substring_finds_private_channel() -> None:
    dialogs = [
        FakeDialog(FakeEntity(id=3842823062, title="blsspainrussia снайп")),
        FakeDialog(FakeEntity(id=1, title="unrelated")),
    ]

    matches = local_dialog_matches(dialogs, "blsspainrussia", limit=20)

    assert [match["chat"]["title"] for match in matches] == ["blsspainrussia снайп"]


def test_local_dialog_matching_is_case_insensitive_and_deduplicated() -> None:
    entity = FakeEntity(id=3842823062, title="BLSspainRussia Снайп")

    matches = local_dialog_matches(
        [FakeDialog(entity), FakeDialog(entity)], "blsspainrussia", limit=20
    )

    assert len(matches) == 1
