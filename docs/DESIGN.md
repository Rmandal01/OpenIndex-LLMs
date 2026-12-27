# How Index looks

Index is quiet: grey tones, one typeface, one main thing on each screen. The agents' faces are the only colour; red is only for errors and deleting. The values live in `apps/frontend/src/index.css`. Use its classes (`btn`, `btn-primary`, `icon-btn`, `field`) and the parts in `ui.tsx` before writing new ones.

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
| Text | 24 page title, 18 dialog title, 15 messages, 14 the rest, 12 secondary; 16 in fields on touch screens |
| Space | 4, 8, 12, 16, 24, 32, 40; inside small controls also 2, 6, 10 |
| Page | 24 at the sides, 56 header; messages up to 768 wide, settings 672 |
| Corners | 4 boxes in text, 8 fields and rows, 12 menus, 16 cards, 24 dialogs and bubbles, 28 the message box, buttons fully round |
| Icons | 16; 14 in menus, lists and text; 12 beside 12 px text |
| Buttons | 36 high, 32 in cards and lists, icon buttons 28 |
| Touch | everything you can press is at least 44 high, except links in text |

A few old places still use 20 or 28 for space. New code doesn't.

## Controls

- One filled button for each card, dialog or section at most. It stands last, at the right.
- On touch screens a control really has its 44 px. No invisible areas, which could overlap.
- On and off is a `Switch` beside the setting's name. It applies at once.
- What can't be undone asks again: in place (`ConfirmButton`), or in a dialog if it is serious.
- What shows on hover also shows on focus, and always on touch screens.
- An icon alone needs an `aria-label`. A state is never only a colour or only an icon.

## States

- Focus: a 2 px ring that nothing covers. Index never puts it on "Allow" or "Delete" by itself.
- Needs you: the filled pill "Needs approval". Nothing else in the sidebar is filled.
- Working: a small spinner and a word. With reduced motion, nothing moves that doesn't have to.
- Empty: one sentence that says what goes there. Error: next to what failed, with what to do now.

## Narrow windows

Check 1280, 768 and 390 px in both themes. Nothing scrolls sideways. If text and control don't fit side by side, the control goes below. Side panels cover the page instead of squeezing it.

## Approval cards

The question stands first, in Index's own words. Text from outside (titles, names, reasons) never becomes part of it and never looks like Index: it stands below, in its own box, or with a label such as "Auto review:". The names of the agent and the app may stand in the question, shortened if they are long. The app, the exact name of the tool, the warnings and the whole input stay visible while the card waits, and one can see when there is more to scroll. A fixed sentence says the most that can happen, never less, and the backend decides when it applies. No button gets the focus by itself. When buttons stack, Deny is at the bottom. Every change here needs a security review.
