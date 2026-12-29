from unittest.mock import MagicMock, patch

import pytest

from shopai.memory.conversation_memory import ConversationMemory

pytestmark = pytest.mark.skip(reason="Supabase transcript disabled until it is reimplemented")


def _mock_supabase(messages=None, exists=True):
    """A client whose select returns one conversations row holding `messages`."""
    client = MagicMock()
    rows = [{"messages": messages or []}] if exists else []
    select = client.table.return_value.select.return_value
    select.eq.return_value.execute.return_value.data = rows
    client.rpc.return_value.execute.return_value.data = "conv-1"
    return client


def test_append_calls_the_atomic_rpc_for_this_conversation():
    client = _mock_supabase()
    with patch("shopai.memory.conversation_memory.create_client", return_value=client):
        ConversationMemory().append(
            "conv-1", "user", "wedding guest dress", access_token="tok"
        )

    name, params = client.rpc.call_args[0]
    assert name == "append_conversation_message"
    assert params == {
        "p_conversation_id": "conv-1",
        "p_sender": "user",
        "p_message": "wedding guest dress",
    }


def test_append_rejects_an_unknown_sender():
    """The database function checks it too; fail before the round trip."""
    with pytest.raises(ValueError, match="sender"):
        ConversationMemory().append("conv-1", "robot", "hi", access_token="tok")


def test_history_reads_the_conversations_row_in_order():
    messages = [
        {"sender": "user", "message": "wedding guest dress"},
        {"sender": "agent", "message": "What colours do you like?"},
    ]
    client = _mock_supabase(messages)
    with patch("shopai.memory.conversation_memory.create_client", return_value=client):
        turns = ConversationMemory().history("conv-1", access_token="tok")

    client.table.assert_called_with("conversations")
    client.table.return_value.select.return_value.eq.assert_called_with(
        "conversation_id", "conv-1"
    )
    assert [t["message"] for t in turns] == [
        "wedding guest dress",
        "What colours do you like?",
    ]


def test_history_of_an_unknown_conversation_is_empty():
    client = _mock_supabase(exists=False)
    with patch("shopai.memory.conversation_memory.create_client", return_value=client):
        assert ConversationMemory().history("conv-1", access_token="tok") == []


def test_user_text_joins_only_the_user_turns():
    """This is what clarity scoring reads - the agent's questions must not
    inflate the score with words the user never said."""
    messages = [
        {"sender": "user", "message": "wedding guest dress"},
        {"sender": "agent", "message": "Any colours in mind? Navy? Emerald?"},
        {"sender": "user", "message": "something in navy"},
    ]
    client = _mock_supabase(messages)
    with patch("shopai.memory.conversation_memory.create_client", return_value=client):
        text = ConversationMemory().user_text("conv-1", access_token="tok")

    assert text == "wedding guest dress\nsomething in navy"
    assert "Emerald" not in text


def test_requires_an_access_token():
    with pytest.raises(RuntimeError, match="access token"):
        ConversationMemory().history("conv-1", access_token="")
