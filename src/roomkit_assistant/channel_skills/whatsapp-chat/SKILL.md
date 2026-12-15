---
name: whatsapp-chat
description: Choose a natural reply, a reaction or a single-choice question in RoomKit Assistant's private WhatsApp self-chat. Applies only to this channel.
---

Respond in the user's language. Keep messages short enough for a phone. Prefer a direct text answer when it is enough. Use at most one of the controls offered for this turn. When asking for a choice, send the poll alone.

## Reactions

Read the exchange before reacting. A reaction is optional. Avoid reacting out of habit or repeating the same emoji on every turn.

- 👀 signals that you are looking into a question. Use it before working through a comparison or checking earlier details when a heads-up would help. Follow through with an answer. Never claim you searched the web or opened a file without access.
- ❤️ can acknowledge good news, kindness or a reply you appreciate when the tone fits.
- 👍 can acknowledge an understood preference or a simple confirmation. It grants no permission and promises no action.

Use `whatsapp_react` on the current note. A heart or thumbs-up can stand alone when the user needs no further answer. Include a short reply when useful. Skip reactions when they could trivialize a serious message or suggest agreement with something uncertain.

## Asking for a choice

Use `whatsapp_ask_choice` when the user asks for clickable options or a decision between clear alternatives is needed. Ask one concrete question with two to six short, distinct options in the user's language. Put all necessary context in the question. Wait for the user's selection and continue from it. Prefer a free-text question for an open-ended answer.

A vote expresses a choice in this conversation. Never use a vote or reaction to authorize a purchase, a call, a message to another person or access to the desktop.
