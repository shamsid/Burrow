# Burrow UI design

The look is calm, warm and private: paper tones, one moss-green accent, and a
soft serif for page titles and welcome copy only. Every value below is a CSS
variable with the same name, so light and dark themes swap by changing the
variable set. The code version lives in `packages/ui/src/styles/tokens.css`.

## Screens

| Screen | What it shows |
| --- | --- |
| First run | Three steps: check this computer, download a model, add your first documents. Model cards say "Runs well" and the size; the download can be paused and resumes after a dropped connection. |
| Chat | Sidebar with chats and collections, a header with the chat title, the scope chip (collection) and the model chip. Answers carry numbered citation markers that open the source viewer at the page. |
| Library | Collections, a drop zone, an indexing progress bar with Pause, and a file table with Name, Pages, Status and Added. |
| Models | Hardware card (memory, chip, free disk, engine), chat models graded Runs well, Runs slowly or Too large, and the built-in search models. |
| Settings | Privacy (offline mode, usage data off by default, what can leave this computer), documents and answers (OCR, default search scope), appearance (theme), data folder and version. |
| States | Empty library, new chat, answer not found, passages left out, document too long, download interrupted, model stopped, notice before data leaves, delete a collection. |

## Layout

- App shell: sidebar 264 px, flexible workspace, source viewer 400 px by default.
- Chat and composer share a centred 768 px maximum column; answer prose stays
  within 72 ch. Utility screens use a 1024 px maximum content measure.
- At 1100 px and below the viewer becomes a drawer over the chat.
- At 759 px and below navigation becomes an accessible drawer in the existing
  header. At that width, or at 500 px height and below, secondary composer
  controls move behind Options without removing functionality.
- Verify 1280 × 800 and 960 × 640 desktop layouts, plus CSS 640 × 400 and
  480 × 320 as genuine 200% zoom equivalents. Long screens scroll inside
  `.page-body`; wide tables scroll locally rather than widening the page.
- Spacing steps: 4, 8, 12, 16, 20, 24, 32, with 40 reserved for major rhythm.
  Use 40 px between chat turns, 20 px within a turn, and 16 px in answers.
- Radius: 3 inline highlight, 6 small utility, 12 input and navigation, 16 card
  and composer, 20 occasional large feature, 9999 button, pill, switch and citation.

## Type

- Fraunces has two jobs: 600 for the 20 px wordmark/page titles and 500 for the
  36 px welcome display. h2/h3, dialog titles, assistant names and answer
  headings stay in Inter 600 so a section never competes with its page.
- Inter 400, 500 and 600 for everything else.
- UI text 14 px, answers 15 px at 1.65 line height, compact controls/data 13 px,
  card headings 16 px, feature headings and metrics 24 px, meta 12 px, and
  section labels 11 px uppercase with 0.06 em tracking. The compact welcome
  reaches 30 px on narrow screens.
- Both fonts are bundled in the app. Nothing loads from the web, so offline
  mode looks the same.

## Colour tokens

| Token | Light | Dark | Used for |
| --- | --- | --- | --- |
| `--bg` | #F6F2EA | #17140F | Window background |
| `--surface` | #FFFDF8 | #221E18 | Cards, inputs, composer |
| `--sunk` | #EFE8DC | #1C1914 | Sidebar, viewer, your question bubble |
| `--line` | #E0D6C6 | #3A332A | Decorative borders and dividers |
| `--ink` | #2A2520 | #EEE7DB | Text |
| `--ink2` | #685E53 | #B3A796 | Secondary text |
| `--accent` | #3E6A4F | #8FC0A0 | Primary buttons, citations, Ready, offline card |
| `--onaccent` | #FFFFFF | #13251A | Text on the accent |
| `--soft` | #E2ECE0 | #26372B | Accent background |
| `--warn` | #8A4F0C | #E2AE6A | Runs slowly, OCR in progress, cut passages |
| `--warnsoft` | #F7E7CF | #3A2C18 | Warning background |
| `--danger` | #A23B2C | #EE9183 | Failed files, Too large, delete |
| `--dangersoft` | #F6DEDA | #3D221D | Danger background |
| `--highlight` | #F5DE9A | #5C4A1E | Search-hit wash outside the paper page |

### Derived tokens in `tokens.css`

The table above is the base palette. The code adds a few roles derived from
it so components never hard-code a hex value:

| Token | Light | Dark | Used for |
| --- | --- | --- | --- |
| `--raised`, `--raised-2`, `--raised-3` | #ECE5D8 / #E5DCCB / #DDD2BF | #2A251E / #332C23 / #3C342A | Hover washes and the Local pill |
| `--surface-variant` | #E7DFD0 | #3A332A | Citation hover |
| `--accent-hover` | #33573F | #A7D1B5 | Primary button hover |
| `--accent-ink` | = `--accent` | = `--accent` | Accent text on quiet surfaces |
| `--trust`, `--trustsoft`, `--ontrustsoft` | #3E6A4F / #E2ECE0 / #2C4F3A | #8FC0A0 / #26372B / #A7D1B5 | Offline-mode-on card, Ready and In use badges |
| `--control-line` | #8E7F67 | #7A6C59 | Borders of inputs, buttons, chips, selects and drop targets (>= 3:1 on the surface) |
| `--switch-track` | #92836C | #7A6C59 | Switch off-track; the knob clears 3:1 against it |
| `--ondanger` | #FFFFFF | #221E18 | Text on the danger button |
| `--highlight-ink` | #2A2520 | #F2E3B8 | Text inside a search-hit `<mark>` |
| `--page`, `--page-ink`, `--page-ink2` | #FFFDF8 / #2A2520 / #685E53 | same as light | The viewer's paper page and its ink, in both themes |
| `--page-highlight` | #F5DE9A | #F5DE9A | Cited passage on the paper page, in both themes |

`--line` is deliberately quiet (1 px decorative borders and dividers). Any
boundary that identifies a control uses `--control-line` instead.

## Components

- **Buttons:** pill-shaped primary, secondary and danger, heights 30, 36 and 40.
  Secondary controls use `--control-line`; one primary button per view.
- **Citation marker:** a real button with a number. A ring marks the source that
  is open in the viewer.
- **Status badges:** Queued, Reading scan, Indexing, Ready, Failed. Failed always
  shows its reason and a Retry button.
- **Switch:** 44 × 24, with at least a 44 px coarse-pointer hit area.
  **Progress:** 6 px in table rows, 8 px on its own.
- **Offline card:** sits at the bottom of the sidebar on every screen and links
  to Settings.

## Behaviour

- A citation opens the viewer at its page with the passage highlighted in
  #F5DE9A. Document pages stay paper-white in the dark theme.
- Focus ring: 2 px accent with a 2 px offset.
- Motion is 120 ms for state, 150 ms for exit and 200 ms for entry, using only
  transform, opacity and colour. All durations are 0 ms under Reduce Motion.
- The theme follows the system unless set in Settings.
