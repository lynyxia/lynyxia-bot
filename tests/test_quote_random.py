"""Unit tests for the keyset-based random quote lookup.

These verify the query strategy without a live database; the integration tests
in ``test_database.py`` still exercise the real queries when configured.
"""

from __future__ import annotations

from bot.database.models import ChatMessage
from bot.database.repositories.chat_message import ChatMessageRepository


class FakeResult:
    def __init__(self, value: object) -> None:
        self.value = value

    def one(self) -> object:
        return self.value

    def scalar_one_or_none(self) -> object:
        return self.value


class FakeSession:
    def __init__(self, results: list[object]) -> None:
        self.results = results
        self.statements: list[object] = []

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def execute(self, statement: object) -> FakeResult:
        self.statements.append(statement)
        return FakeResult(self.results.pop(0))


class FakeDatabase:
    def __init__(self, results: list[object]) -> None:
        self.session_obj = FakeSession(results)

    def session(self) -> FakeSession:
        return self.session_obj


def sample_message() -> ChatMessage:
    return ChatMessage(
        id=5,
        channel_id="7",
        user_id="42",
        username="chatter",
        content="a quote",
    )


def repo(results: list[object]) -> tuple[ChatMessageRepository, FakeSession]:
    database = FakeDatabase(results)
    return ChatMessageRepository(database), database.session_obj  # type: ignore[arg-type]


async def test_random_quote_seeks_from_random_id(monkeypatch) -> None:
    repository, session = repo([(1, 9), sample_message()])
    monkeypatch.setattr(
        "bot.database.repositories.chat_message.random.randint", lambda _lo, _hi: 5
    )

    message = await repository.get_random("7")

    assert message is not None and message.content == "a quote"
    assert len(session.statements) == 2
    candidate_sql = str(session.statements[1])
    assert "ORDER BY chat_messages.id" in candidate_sql
    assert "chat_messages.id >=" in candidate_sql
    assert "random()" not in candidate_sql


async def test_random_quote_wraps_when_id_lands_in_a_gap(monkeypatch) -> None:
    first = sample_message()
    repository, session = repo([(1, 9), None, first])
    monkeypatch.setattr(
        "bot.database.repositories.chat_message.random.randint", lambda _lo, _hi: 9
    )

    message = await repository.get_random("7")

    assert message is first
    assert len(session.statements) == 3


async def test_random_quote_empty_channel_returns_none() -> None:
    repository, session = repo([(None, None)])

    assert await repository.get_random("7") is None
    assert len(session.statements) == 1


async def test_excluded_users_are_part_of_the_seek(monkeypatch) -> None:
    repository, session = repo([(1, 9), sample_message()])
    monkeypatch.setattr(
        "bot.database.repositories.chat_message.random.randint", lambda _lo, _hi: 5
    )

    await repository.get_random("7", ("42",))

    candidate_sql = str(
        session.statements[1].compile(compile_kwargs={"literal_binds": True})
    )
    assert "user_id NOT IN ('42')" in candidate_sql
