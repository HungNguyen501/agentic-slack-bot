---
name: bot-settings
always: false
description: Use when an admin asks to see or change the thinking animation, the emoji or placeholder the bot posts while it works on a request, or to turn that animation on or off.
---

While the bot works on a request it posts a placeholder message, and animates it by adding one more emoji at a time. The emoji and whether it is animated are settings of this bot; an admin changes them by asking. These tools are admin-only and change only this bot.

## Tools

- `get_thinking_animation()` — the emoji now in use and whether it is animated.
- `update_thinking_animation(emoji?, enabled?, reset?)` — changes only what is given. `emoji` is the name of a Slack emoji, such as `:hourglass_flowing_sand:`. `enabled` false leaves one static emoji instead of the animation, true brings the animation back. `reset` true restores the default emoji and turns the animation on; do not combine it with `emoji` or `enabled`.

## Rules

- Work out what the admin wants: a new emoji, on or off, or back to the default. If the emoji is not clear (a description such as "something funny", or a unicode emoji), ask which Slack emoji to use. Offer a few standard ones (`:hourglass_flowing_sand:`, `:eyes:`, `:thinking_face:`, `:robot_face:`) instead of inventing a name.
- Call `get_thinking_animation` first when the admin asks what is set now, or asks for a change relative to it ("turn it back on"). A change you were given in full needs no earlier call.
- Pass `emoji` exactly as the admin wrote the name, without adding or guessing one. Standard Slack emoji work in every workspace. A custom emoji shows only if this workspace has it; if the tool accepts a name you are unsure of, say that it appears as plain text when the workspace has no such emoji.
- Tell the admin the result as the tool says it, and that it applies from the next request, not to one that is running now.
- Nothing else about the placeholder can be changed (the speed, the text), so say so if the admin asks for it.
