# Lekhani

Lekhani was called BolType until version 33

Version 38 adds a glass interface that follows Windows transparency and animation settings.

Hold **Right Ctrl**, speak English, Hindi, Marathi or a mix, let go: it is typed into the app you are using. Windows only.

- Tap Right Ctrl twice to keep listening hands-free, once to stop. Esc throws it away.
- Right-click the pill or the tray icon to change the language or open the settings.
- "uh", "um", "अं" and stuttered words are left out. More words to leave out: Dictionary. "scratch that" removes the last sentence.
- "at 2, actually 3" writes "at 3". "number one ... number two ..." writes a numbered list.
- Ctrl+Alt+Z types the last dictation again.
- Style > Clean-up fits spaces and capitals around the cursor or selection.
- **Misheard names** from your Dictionary are corrected from the meaning of the sentence ("run it on kegel, the GPU is free" becomes Kaggle; "kegel exercises" stays). This needs the server; one word takes about half a second.
- Try again on Home or in the pill menu copies a fresh transcript of the last recording.
- Ctrl+Alt+L switches between Auto, Marathi + English, Hindi + English and English. PyCharm also uses Ctrl+Alt+L. Change it under Settings > Shortcuts.
- **Your voice:** if you switch it on (Meetings page), Lekhani learns your voice from your dictations and marks you as "You" in call notes. Only numbers are kept, encrypted, on this PC; one button deletes them.
- **Calls:** notes start and stop by themselves with a Google Meet, Zoom, Teams or other call; Meetings page to change that. Lekhani only asks Windows which program uses the microphone.
- **Meetings:** Ctrl+Alt+N starts and stops note taking in any app. It writes down your microphone and what the PC plays, live, then makes a title, summary, decisions and to-do list. You can add your own notes, ask questions about it, copy it or save it as a file.
- Notes can go to your own Telegram chat (through your bot on the server, `server/send.py`) or as a copy into a folder, for example one that Google Drive syncs.
- Or into the folder "Lekhani notes" in your own Google Drive (existing "BolType notes" folders are reused) (`boltype/drive.py`): install Google's Drive app, sign in there, and press Connect Google Drive on the Meetings page. Without that app you can connect with your own Google key instead.
- **Start note taker on the pill:** move the mouse onto the floating pill and press it; during a meeting the same button shows the time and stops the notes. Dictation and commands keep working with their keys meanwhile; commands are left out of the notes. Silence doesn't stop the notes; after 5 hours they stop by themselves. The microphone beside it starts a dictation.
- **Live words in meetings:** the line "Now" shows what is being said, every two seconds or so; the accurate text takes its place up to half a minute later. They also appear above the pill's buttons.
- **The sound of a meeting** is saved on this PC only (`meetings/sound` in Lekhani's data folder, about 58 MB an hour). Press a time in the transcript to hear it from there. Meetings > Options switches it off; deleting a meeting deletes its sound here.
- **Sound to Google Drive:** with your Drive connected, a meeting's sound moves there after 3 days (folder "Meeting sound"), or at once with a button. It is deleted from the PC only when Google has the whole file. Meetings > Options switches this on or off; the text stays on the PC.
- A click on "Your notes are ready" opens them.
- **Transcript like a chat:** your words on the right, everybody else's on the left with a colour for each person, and the time beside every message.
- **One conversation, one filter:** the transcript shows everybody in order, during and after the meeting; the row above it shows one person only.
- **Speakers:** notes tell the voices apart (You, Speaker 1, Speaker 2); choose a name above the transcript, then Rename. Voice prints are never saved.
- **Quiet speech:** a small voice model decides whether somebody speaks when it is about as soft as the room.
- With Google Drive connected, everything you dictate also goes there, one document per day, and the Notes page as another. Switch it off on the Meetings page.
- **Snippets:** say a short phrase, a whole text is typed. **Rewrite:** select text and press Ctrl+Shift+Alt+1 to 4.
- **Learns from you:** fix a wrong word in the text after dictating (or press Correct on Home) and it is written right from then on. Real words such as "cloud" are only suggested, under Dictionary. It reads the text box it typed into for up to 90 seconds, on this PC only, never password boxes.
- **Live words:** double-tap the key and speak: words appear at the cursor as you talk, then the final transcript corrects them. While you hold the key they show in the pill, because Windows loses letters typed with Ctrl down. Click or type elsewhere and Lekhani stops, so it never deletes your own text.
- **Say "press enter"** at the end and Lekhani presses Enter after typing. On by default, with a switch in Settings. Never in a terminal.
- **Meetings** can go into folders and be searched, and summaries can be written in English, Marathi or Hindi (Meetings page > Options).
- **Ask all your meetings:** searches saved meetings or the selected folder, answers with meeting links, and shows the passages if your server is unavailable.
- **What did I miss?:** catch up on the last 5 minutes, 15 minutes, or the whole meeting while notes are still being taken.
- **Copy for ChatGPT or Claude:** the Transcript tab of a finished meeting copies the whole transcript, alone or with instructions for clear notes. Works without a server.
- **Write the summary again in…:** rewrite a finished meeting in English, Marathi or Hindi and keep your notes, speaker names and completed to-dos.
- **Only this laptop:** Settings > Where speech becomes text. Nothing goes to the server then; AI writing, grammar and summaries are off.
- **Your own shortcuts:** Settings > Shortcuts. Click a box and press the new keys; empty means off.
- **Lecture notes:** Meetings > Options > Write notes as. Key points, terms, homework and exams, and questions to revise instead of decisions and to-dos.
- **Backup:** Settings > Backup saves your dictionary, corrections, snippets and settings in a file for another laptop, without dictations, notes or server data.
- **Dictionary:** also matches names heard split, joined or in the other script (for example "git hub" or "गिट हब" → "GitHub").
- **Paragraphs & spoken lists:** long dictations split into paragraphs outside chats (Style > Clean-up), and "first ... second ... third ..." (also Marathi/Hindi) becomes a numbered list.
- The pill warns during dictation when the microphone sends no sound or is very quiet.
- If a microphone drops out, Lekhani switches to another input and keeps the sound already recorded for your dictation or meeting.
- Settings > Speaking marks the microphone in use.
- **Quiet while dictating:** mutes other apps while you dictate (Settings > Speaking); stays off during calls and meetings.
- **Names from the screen:** spells names the way they appear in the box you write in, read on this PC only and never saved (Dictionary).
- **Code words:** in code editors, spoken styles ("camel case user name"), file names ("main dot py") and matching identifiers are formatted automatically (Style > Clean-up).
- **First-time guide & calmer Settings:** a 4-step guide runs once on first start (or from Settings > Show the guide), and Shortcuts, Backup and About sit behind "More settings".
- **Insights:** words per day, speed and time saved. Open it from the side menu or **View Insights** on Home.
- **What you said:** Copy and Correct are on each Home history row. Open **More** for Copy my exact words (when available), To notes and Delete.
- **Look:** full-colour pages with a fan menu; Menu, Speak and Today stay on every page. Settings > Look changes the pill and the small dialogs. The window uses the browser engine that is part of Windows (WebView2) and opens no other page; without it the older window appears.
- English grammar is fixed by Gemma 4 on your server, sentence by sentence as you speak; an answer that is more than a correction is thrown away. Marathi and Hindi stay as spoken.
- **Styles:** formal in email, casual in chats, your choice at work and elsewhere. The app or website in front decides; other apps can be assigned on the Style page.
- **Write for me:** click where the text should go, press Ctrl+Alt+W, say what you need ("email to my professor that I am ill") and tap Right Ctrl.
- Select text, press Ctrl+Alt+X, say what to change ("make this shorter", "मराठीत कर") and tap Right Ctrl.
- **Voice commands:** hold Right Alt (or press Ctrl+Alt+C) and say what to do: "open Chrome", "यूट्यूब वर lofi music लाव", "search weather in Pune", "click Save", "scroll down", "बंद कर". It stops listening by itself. Wishes said in your own words, such as "मला हिशोब करायचा आहे", go to **Lekhni**, our own 4.8 MB model trained from zero; it runs on the PC in a few milliseconds and does nothing when it is not sure. It never presses buttons such as Pay, Send or Delete.
- **Hey Lekhani (trial, off at first):** switch it on under Settings > Shortcuts, then say "Hey Lekhani, open Chrome" without a key. The microphone then stays on; the sound is checked on this PC and thrown away at once.
- The pill expands when you speak and can show up to two lines of live words. Drag it to move it. Its menu has "Move the pill back to the bottom".
- Install or update: `python install.py` in this folder. The first time it downloads the small speech models (64 MB). Settings, history and meetings are in `%APPDATA%\BolType`.

There is no .exe because Smart App Control in Windows blocks programs without a paid signing certificate.

## Where speech becomes text
- **With `models/big/flex.gguf`** (847 MB): this PC writes accurate text by itself, dictations and meetings, without internet. The file is Indic-Transcribe-Flex by Bodhan AI / AI4Bharat, made smaller (weights as Q4_K). It keeps its own license, the Indic Open Model License v1.0, next to it. It isn't part of this repository.
- **With `server.json`** next to `BolType.py`: sound goes over SSH to your own server as you speak (kept there in memory only), where a bigger model (Indic-Transcribe-Flex) writes the text.
  Nothing is stored there, no port is opened, and the worker ends when Lekhani hangs up (after the idle time in the settings). Format: `{"host": "ubuntu@1.2.3.4", "key": "C:/Users/me/.ssh/key"}`.
- **Without it, or when the server can't be reached:** the two small Shruti models on this PC do it, offline.
- To keep everything on this PC, choose "Only this laptop" in Settings, or delete `server.json` and restart Lekhani.
- Server folder `~/boltype-asr`: `worker.py`, `editor.py`, `one.py` and `send.py` (from `server/`), `gemma.gguf`, `llama/`, `flex.gguf`, transcribe.cpp 0.6.0 in `tc/`, Python packages in `venv/`.

## Code
| File | What it does |
|---|---|
| `boltype/core.py` | key gestures, cutting audio at pauses, punctuation, English letters, dictionary |
| `boltype/engine.py` | speech to text; Auto runs the Hindi and the Marathi model and keeps the surer one |
| `boltype/remote.py`, `server/worker.py` | the bigger model on your own server |
| `boltype/win.py` | key listener (it only hears about keys afterwards, so it can't block the keyboard), typing into other apps, start with Windows |
| `boltype/app.py` | pill, tray icon, saved data, dictation flow |
| `boltype/learn.py` | learning from your corrections |
| `boltype/page/` | the window: one web page |
| `boltype/face.py` | connects the page to the app |
| `boltype/webview.py` | shows the page with WebView2 |
| `boltype/window.py` | the older window (used if WebView2 is missing) and the small dialogs |
| `boltype/meeting.py`, `boltype/loopback.py` | the note taker, and hearing what the PC plays |

Tests: `python tests/test_core.py`. 

## Credits and licence
- Built with Indic-Transcribe-Flex from Bodhan AI / AI4Bharat (Indic Open Model License v1.0). Base model: Canary-1B-v2 by NVIDIA (CC-BY-4.0). Grammar and editing: Gemma 4 E2B by Google (Apache License 2.0) with [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT). Run with [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp).
- Words shown while you speak: [TinyASR](https://github.com/dkaraush/tinyasr) by Telegram, Apache License 2.0, run inside WebView2 on this PC (`boltype/ear.py`, `boltype/page/ear.js`).
- Speech models: [Shruti](https://huggingface.co/udgamlabs/Shruti-ONNX) Hindi and Marathi by Udgam Labs, Apache License 2.0, see `models/NOTICE`.

The window's letters are Mukta by Ek Type (`boltype/page/fonts/OFL.txt`) and Tiro Devanagari Marathi by Tiro Typeworks (`boltype/page/fonts/OFL-Tiro.txt`), both under the SIL Open Font License 1.1.
