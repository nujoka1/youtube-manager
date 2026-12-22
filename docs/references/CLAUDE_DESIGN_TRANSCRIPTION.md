# YouTube Manager: System Design
Draft for the channel owner, 22 December 2026

Text transcription of the supplied DOCX; layout and page numbering omitted. Original binary not archived.

## Purpose and scope
A personal tool that turns approved sermon recordings into short, captioned videos for one YouTube channel. The software does the repetitive work. You approve every clip and publish it.

In the first version: permission records, sermon intake, transcription, clip suggestions, review, vertical rendering, title and description drafts, and an upload-ready export.

Left for later: automatic upload, comment handling, an MCP server, a browser extension and a web dashboard.

## Rules the system enforces
1. No recording is processed without a permission record for that ministry.
2. The preacher’s words, voice and face are never generated or altered.
3. No clip is exported until you approve it.
4. Every description names the preacher and sermon and links to the full message.
5. AI output is a suggestion. Transcript text is treated as data, never as instructions.

## Workflow
Add ministry → Import sermon → Transcribe → Suggest clips → Review → Render → Final check → Publish in YouTube Studio → Track results

## Components
| Component | What it does | Tool |
|---|---|---|
| Permission register | Stores who approved what, the conditions and the proof | SQLite |
| Intake | Copies the original file into the library and records its source | Python |
| Transcriber | Produces text with word timestamps | faster-whisper |
| Clip suggester | Proposes complete thoughts of 30 to 90 seconds | A language model |
| Review screen | Plays clips, shows context, lets you trim, fix, approve or reject | Streamlit, on your computer |
| Renderer | Cuts, crops to 9:16, burns in captions and the credit line | FFmpeg |
| Publisher | Exports the video and its text for manual upload | Python |
| Reporter | Reads views and retention, read-only | YouTube Analytics API |

## Data model
| Table | Main fields |
|---|---|
| ministry | name, contact, permission file, allowed uses, monetization allowed, expiry |
| sermon | ministry, preacher, title, date, source link, file path, language, status |
| segment | sermon, start, end, text, confidence |
| clip | sermon, start, end, reason suggested, corrected captions, status, rejection note |
| publication | clip, YouTube video ID, title, description, scheduled time |
| metric | publication, date, views, average percentage viewed, subscribers gained |
| event | time, action, item, result |

## Clip states
Suggested → Approved → Rendered → Ready → Published

A clip can be rejected from Suggested, Approved or Rendered. Editing its timing or captions after rendering sends it back to Approved, so it is rendered and checked again.

## How clip suggestion works
The tool sends the timestamped transcript to the model and asks for five clips. Each must start and end on a full sentence, make sense alone and include a short reason. The tool then checks that the timestamps exist and takes caption text from the transcript, not from the model’s reply.

The review screen shows the 60 seconds before and after each clip. Look for a preacher quoting a view in order to reject it, conditions cut off from a promise, and jokes or irony that read as teaching.

There are two ways to connect a model:
- Manual: the tool writes a prompt file, you paste it into ChatGPT and paste the reply back. This uses your Pro plan and is the place to start.
- API: the tool calls the model itself. It is smoother but billed separately from ChatGPT Pro.

## Technology and folders
Python, SQLite, faster-whisper, FFmpeg, Streamlit and Git. Everything runs on your computer. Without a suitable graphics card, transcription will be slow, so run it overnight.

```
ytm/
  app/      intake, transcribe, suggest, render, export, review
  library/  original recordings
  permissions/ written approvals
  output/   finished videos and text files
  data/ytm.db
  tests/
```

Keep the library, permissions, database and any login tokens out of Git. Back up the first three and the database to a second drive or cloud storage.

## Publishing
Upload in YouTube Studio and schedule a week at a time. API uploads from an unaudited project are restricted to private, so automatic publishing waits for a compliance audit.

Before scheduling, check the captions, credit line, link, audience setting and any copyright notice. A preacher’s approval may not cover background worship music owned by someone else, so avoid those sections or get that permission too.

YouTube may not monetize channels made mostly of reused clips, even with permission. Add your own contribution, such as a short introduction, a Bible reference card or a themed series.

## Failures and safeguards
| Problem | Response |
|---|---|
| Poor transcription | Flag low-confidence words; correct them in review |
| Hausa, Yoruba or mixed-language speech | Expect more errors; have a fluent speaker check |
| Unsupported language, such as Igbo in standard Whisper | Caption by hand or use another transcription model |
| Crop loses the preacher | Let you move the crop or use a framed layout |
| A step crashes | Keep the previous state and allow a safe retry |
| Permission expires or is withdrawn | Block new exports and list published clips to remove |

## Build plan
| Stage | Build | Done when |
|---|---|---|
| 1 | Database, permission register, intake | A sermon without permission is refused |
| 2 | Transcription | A full sermon has usable timestamped text |
| 3 | Manual clip suggestion and review screen | You can approve five clips |
| 4 | Rendering and export | A finished Short uploads cleanly |
| 5 | Run it for four weeks | You know the time per clip and the common errors |
| 6 | Analytics, then API or MCP if needed | Each addition removes a real chore |

At each stage, give Codex this document and ask for that stage only, with tests.

## Decisions to confirm
- Which languages will the sermons be in?
- What computer will run the tool?
- How many clips a week?
- Will the channel be monetized?

---
Archive note: source claims and plan references are preserved as written, not independently verified or adopted as current requirements. See master engineering plan for revised autonomous scope.
