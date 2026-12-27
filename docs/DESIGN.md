# How Index looks

Index is quiet: grey tones, one typeface, one main thing on each screen. Colour is only for the agents' faces and the icons of Google's apps in links; red is only for errors and deleting. The values live in `apps/frontend/src/index.css`. Use its classes (`btn`, `btn-primary`, `icon-btn`, `field`) and the parts in `ui.tsx` before writing new ones.

## Colour

| Name | For |
|---|---|
| `bg`, `raised` | the page; what lies on it: cards, dialogs, menus, the message box |
| `line` | lines, borders of cards and buttons, the background of a chosen or hovered row |
| `edge` | borders of fields, at least 3 to 1 against what is behind them |
| `muted` | secondary text and icons, at least 4.5 to 1, also on a chosen row |
| `fg` | text, and the fill of the one main button |

## Sizes

| What | Pixels |
|---|---|
| Text | 24 page title, 18 dialog title, 17 messages and the message box (27 high), 15 titles in the Library and the search field of Ctrl+K, 14 the rest, 13 secondary in the chat and 12 elsewhere; 16 in fields on touch screens |
| Space | 4, 8, 12, 16, 24, 32, 40; inside small controls also 2, 6, 10 |
| Page | 24 at the sides, 56 header; messages up to 768 wide, settings 672 |
| Corners | 4 boxes in text, 8 fields and rows, 12 menus, 16 cards, 24 dialogs and bubbles, 28 the message box, buttons fully round |
| Icons | 16; 14 in menus, lists and text; 12 beside 12 px text |
| Buttons | 36 high, 32 in cards and lists, icon buttons 28 |
| Touch | everything you can press is at least 44 high, except links in text |

A few old places still use 20 or 28 for space. New code doesn't.

## Controls

- One filled button for each card, dialog or section at most. It stands last, at the right. Only in Index's questions does it stand first, at the left.
- On touch screens a control really has its 44 px. No invisible areas, which could overlap.
- On and off is a `Switch` beside the setting's name. It applies at once.
- What can't be undone asks again: in place (`ConfirmButton`), or in a dialog if it is serious.
- What shows on hover also shows on focus, and always on touch screens.
- An icon alone needs an `aria-label`. A state is never only a colour or only an icon.

## States

- Focus: a 2 px ring that nothing covers. Index never puts it on "Yes" or "Delete" by itself.
- Needs you: the filled pill "Needs approval". Nothing else in the sidebar is filled.
- Working: in a chat, the line described under Motion. Elsewhere, a small spinner and a word.
- Empty: one sentence that says what goes there. Error: next to what failed, with what to do now.

## Motion

Motion shows that something is new or that an agent is working. It never makes anyone wait.

- Only `opacity` and `transform` change, for 120 to 220 ms, with `ease-out`. The working line and spinners are the exceptions: they run until the work is done.
- Each thing comes in once, when it is new. Nothing comes in when a chat is opened, however much is in it.
- The working line is one line: the agent's small face, swaying, and a few words for the current step. Light runs through the words, which change with each step.
- A reply comes out evenly, word by word, however unevenly it arrives. A new word fades in for 160 ms. When the reply ends, the rest follows within 0.3 seconds; when it stops or fails, at once. A link appears only when it is whole, together with the place it leads to.
- Index's questions never move or fade in. They stand there at once, and so do their buttons. No question waits for an animation or for text that is still coming out. When one appears, the text before it is shown in full at once, and nothing above it changes its height while it is open.
- With reduced motion nothing moves: things are there at once, the face and the light stand still, spinners don't turn, and scrolling jumps. The words still say what happens.

## Narrow windows

Check 1280, 768 and 390 px in both themes. Nothing scrolls sideways. If text and control don't fit side by side, the control goes below. Side panels cover the page instead of squeezing it.

## Index's questions

Index asks in the conversation, in its own words: "Let Ines rename Trip notes to Trip notes 2?" The shield icon before "Needs your OK" and the buttons are the mark of such a question, because no reply can make them. The icon stands nowhere else in the page. The line at the side is decoration: a formula can draw one.

The input may be folded away only if Index's sentence says everything that is in it. The backend decides that, by the tool's address, its exact name and every argument, and looks up the names itself. The page has a fixed sentence for each kind of question. If anything is missing or unknown, the general question comes, with the app, the exact name of the tool and the whole input open. A command is always shown whole, never cut or scrolled inside a box, with the buttons after its last line.

Visible without a click: what is done and to what, everyone it goes to, everything that leaves the user's account in full, how much is affected, effects one can't see, warnings and reasons, and how long a yes counts. A fixed sentence says the most that can happen, never less. Where Index can't tell, the question says so, in the quieter colour, so that the definite warnings stand out.

Names and text from outside go through reveal() and stand in a `<bdi>`. In a question, each name has its own background and is cut at 80 characters, with the full name below. Other text from outside has a label such as "Auto review:".

Only the buttons are a yes. "Always allow" never stands beside a sentence, because one tool can do more than the sentence says. No button gets the focus by itself, and none answers in the first half second, so a double click can't answer two questions. A click also counts only if the button has been in view and uncovered for half a second, without moving up or the chat changing its size (`guardQuestions` in `NeedsOk.tsx`), because it may have been meant for something that was there before. This holds for the mouse and touch; by keyboard only the first half second counts. Yes stands before No.

Every change here needs a security review.
