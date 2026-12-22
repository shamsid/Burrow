"""Chat with citations (M1-08 to M1-11, M1-16).

``service.py`` stores chats and answers questions; ``prompt.py`` fits the
passages and history to the model; ``citations.py`` checks the [n] markers;
``history.py`` searches saved chats (M1-17).
``api/chats.py`` serves them, with answers streamed as Server-Sent Events.
"""

from burrow_engine.chat.service import ChatBusy, ChatService, UnknownChat, UnknownPassage

__all__ = ["ChatBusy", "ChatService", "UnknownChat", "UnknownPassage"]
