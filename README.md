# Penguin's Storyboard

One idea in, one finished movie out, made on your own Mac.

You type what the movie is about. A writing model on your computer writes the script, an image model draws
every shot, a video model films it, Claude composes music to its exact length, and the app joins it all into
one file with sound. You can read and change everything along the way, or press one button and come back later.

![The storyboard: an idea box, your projects and the queue](docs/storyboard.jpg)

It runs entirely on your machine and opens in your browser. Nothing is uploaded, with three exceptions that
are listed under [What goes online](#what-goes-online).

## The five sections

**Movies.** The storyboard. Describe an idea, pick a length, and the script writer fills in the look, the
characters and every shot: what the picture shows, how the video moves, and a line of narration. Each character
gets a picture of their own and every shot they are in is drawn from it, so they stay the same from shot to
shot. Everything you ask for lines up in one queue. Night mode holds the queue until a time you choose and
then works through it while you sleep, keeping the Mac awake.

Two things for scenes and for words. **Continue this scene**: under every finished video is a button that adds a
shot right after it, starting on that video's last frame. Say what happens next and the scene carries on past
five seconds, as many times as it needs. **Captions**: tick one box and every narration line is shown on the
movie while its shot plays, in one of three looks and three sizes, at the bottom or the top. Any shot can also
carry a title, big words over the picture such as CHAPTER ONE. A button on each shot shows its words on its
picture before anything is made, and a .srt file with the captions is saved next to the movie.

**Characters who speak, with lip sync.** A shot's line can be said by a character in a voice of their own
instead of the narrator's: choose the voice in the "Spoken by" list under the line. With LTX 2.5 as the video
model (see Models), such a shot is filmed to its line. The line is read aloud first, and that recording is handed
to the video model as the clip's sound, so the mouth of the character who says it moves with the words. When the
movie is put together, the line plays exactly where the mouth expects it. A box next to the voice switches this
off for a shot whose speaker is off screen: the line is then heard over whoever is in the picture, which makes a
good reaction shot.

**Music videos and commercials from your own song or voiceover.** For a music video or a commercial, choose a
sound file (an MP3 of your song, or a commercial's voiceover) on the Movies page or in the project's "Your song"
box. The app listens to it on this computer: Demucs takes the voice apart from the music, Whisper writes down
every word with its time, and the song is cut into shots to the frame. Every sung (or spoken) phrase becomes a
shot that starts just before it, phrases sung close together share a shot of up to 5 seconds, a longer one goes
on in the next shot (a new picture of the same moment, seen closer and from the side), and the music between
them gets shots of its own. About two sung shots in three show the singer (or presenter) singing to the camera;
the third shows the story over the words. The script writer is given the words, the idea and the story shots,
and writes what each story shot shows, the cast (people only) and a few places the singer sings in; the app
puts the singer's shots together from those places (chest up, facing the camera, eyes open), because a small
writing model placed them badly. Those shots are filmed to their slice of the voice, so the lips move with the
song. The finished movie plays your file itself under the picture, exactly as
it is, and its length is the song's. The first time, the song tools set themselves up (about 2 GB, once), in a
folder of their own, `song-engine/`. Singing is harder to lip sync than speech: long held notes and fast words
may look less exact than a spoken line.

**Conversations in one shot.** When a shot has more than one character, "Said by" chooses which of them says the
line (otherwise it is the first name in the shot's Who box). The line can also have an answer: type it in the box
below the line, choose its voice and who answers. The two are read one after the other into one recording with a
short pause, the video model is told who speaks first and who answers, and the captions change from the line to
the answer as it is said. Keep both short: together with the pause they should fit in the shot. An answer belongs
to a line a character says: set the line back to the narrator and the answer is kept but not used, until a
character says the line again.

**Names the voices say wrong.** A project can list words to be read differently from how they are written (its
`say` setting, e.g. `{"Comedeez": "Commadeez"}`): the voices read the second spelling, the captions keep the first.

**Camera.** Each shot has a Camera choice: still on a tripod, slow push in, pull back, pan, tilt, tracking,
handheld, crane up or down, or circling. Its words lead the video prompt, where the model follows them best. Left
on "As the motion line says", the video model tends to push slowly in on almost every shot, so mixing still shots
and other moves makes a livelier movie.

**Your own voices.** Any shot's line can be your own recording: press "Record the line yourself" under it and
say it into the microphone, or drop a sound file on the shot. The movie plays it as you said it, the narrator
never reads over it, and with LTX 2.5 the lips move with it as with any other line. To make a voice of your
own, open "Your voices…" in a movie's Narrator box, record 10 to 30 seconds of someone talking and give it a
name. It joins the voices in the "Spoken by" list: a typed line spoken by it is first read by the narrator voice
nearest its pitch and then turned into it, and a line you recorded can be turned into it as well, keeping your
timing. Make voices only of yourself, or of someone who has said yes; the page says so where a voice is made.
The voice maker is an extra kit on the Models page (Seed-VC, 2.2 GB, Apple silicon Macs); your own recordings
work without it.

![Two character pictures and two shots drawn from them](docs/character-pictures.png)

**Characters.** Every character you have made a picture of, from every movie, on one page. Choose a movie at the
top, and a character goes into it with its name, its description, its picture and its own voice, so it looks and
sounds the same there. A character's own voice is set under their name in a movie's Characters box: one of the
narrator voices (or one of yours) and a pitch, from "much lower (big)" to "tiny". Higher sounds like a smaller
speaker, the way cartoon creatures talk; the length of the line stays the same. Under a shot's line, "Spoken by"
that character reads it in that voice, and with lip sync it is that character's mouth that moves.
The copy belongs to that movie from then on: changing it there leaves the first movie alone. A character copied
into several movies unchanged shows once, with the movies it is in. A star keeps a favourite at the top, and
"+ From your characters" in a movie's Characters box opens the page ready to add to that movie.

**Music.** A music studio (it began as an app of its own, LilyKeys): a playable piano, a score editor that
engraves sheet music, a drum machine, 128 sampled instruments, and Claude as a composing partner. When a
movie's videos are done, Claude writes a cue that is exactly as long as the movie, at a tempo where the picture
cuts land on bar lines. Open the score in the studio to change it by hand or with Claude, then send it back to
the movie with one button. Any piece can be saved as an audio file.

The score is played the way it is written. Soft and loud are really soft and loud, a held chord under a
crescendo swells, an accent bites, and a roll on a drum or a cymbal is a real roll that follows the hairpin
over it. The string staves of an orchestra sound like sections, every instrument has a seat on the stage, and
the whole thing sits in a room, a concert hall or a cathedral. Under the instruments Claude can lay film
sounds: drones, risers, deep hits, a heartbeat, a ticking pulse, wind, rain, the sea, bells, thunder. They are
all made by the app itself, so there is nothing to download for them, and one box switches them off.

Four extras, each a kit of its own on the Models page. **Recorded drums and percussion** put real recordings
in place of the drums the app makes itself: seven drum kits for the drum machine and for scores, an orchestra's
percussion (concert bass drum, snare, cymbals, tam-tam, triangle), hand percussion, and recorded film sounds
(a gong, a cymbal swell, a huge drum, wind chimes, a bowed cymbal). The other two make sound itself instead of
a score: **a song with singing**, written and sung on your computer as the movie's music, and **the sounds of
each shot** (footsteps, rain, traffic), made from a sentence about what is heard there and mixed under the music.
The fourth is **a narrator**: every shot has a narration line, and a voice you pick from about forty reads the
lines aloud over the movie, while the music dips under the voice and comes back up after it. The voice is made
on your computer too.

![The music studio with a film cue open](docs/music-studio.jpg)

**Models.** The picture and video models are big files that do not come with the app. The Models page lists
what the movie maker needs as kits, downloads them with one click each, and tells you what is still missing.
It also has a general Hugging Face downloader that explains a model in plain English before you download it,
and lets you use a different file of the same model family in place of a kit's. A model from another family
can be downloaded, but the movie maker only knows how to drive the families its kits are made of.

The video model can also be LTX 2.5 in place of Wan 2.2. Put one of its distilled model files in
`ComfyUI/models/diffusion_models` and it appears in the Video model list on the Models page. It needs four more
files from [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) (you accept its licence there first):
its prompt reader in `text_encoders`, its video and audio finishers in `vae` and its x2 upscaler in
`latent_upscale_models`. A GGUF copy of the model also needs the ComfyUI-GGUF add-on. The Models page says what
is still missing. LTX is sharper but slower here: about 16 minutes for a 5-second clip on a 32 GB M4, and it
wants 32 GB of memory (on the 24 GB Mac mini a 5-second clip with lip sync took about 15 minutes, leaning on up
to 9 GB of swap). It makes sound along with the picture, which is why it is the model that can film a
character's line with lip sync.

Wan 2.2 A14B (image to video) is the third choice. Put its high-noise and low-noise files side by side in
`diffusion_models` (for example `Wan2.2-I2V-A14B-HighNoise-Q4_K_S.gguf` and `...-LowNoise-Q4_K_S.gguf` from
[QuantStack/Wan2.2-I2V-A14B-GGUF](https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF)) and choose the high-noise
one as the video model. It also needs `wan_2.1_vae.safetensors` in `vae` and the two lightx2v 4-step add-ons
(`wan2.2_i2v_A14b_*_noise_lora_rank64_lightx2v_4step_1022.safetensors` from
[lightx2v/Wan2.2-Distill-Loras](https://huggingface.co/lightx2v/Wan2.2-Distill-Loras)) in `loras`. It uses the same
prompt reader as the usual Wan model. All of it is Apache 2.0.

![The Models page: kits and what is installed](docs/models.jpg)

**Worlds.** A moment of a movie, played live. Under a finished movie, **Play it live** stops the movie where it
is and opens that moment as a place you can move around in. You steer the movie's own characters with W A S D,
Shift slides or dashes, Space jumps, and the mouse or the arrow keys turn the camera. The number keys, Tab, or
the buttons under the picture change who you are; the others wait nearby. Nothing is filmed while you play and
no AI model runs, so it answers at once: the browser draws it, with the three.js that is already in the app. The
Worlds link at the top opens the same page without a movie, with a list of every world there is.

There are two kinds of places. The first is built in code: the black-sky plain of The Great Pour (paint-ribbon
grass, a marbled planet low on the horizon, dripping globes), where the camera follows you. The second is made
from the movie's own picture. When the paused shot has no world yet, the page offers to make one: drag a line to
the horizon, say in a few words what lies round the shot, and press **Make this world**. The picture model then
paints everything round the shot's picture, all the way round, as a job in the app's queue; the app finds where
in it the shot ended up, lays the sharp picture back in, and works out how far away everything is. The world opens
on the movie's own picture. The camera stays where the film's camera stood and turns all the way round, and the
characters walk about in it, behind a stone or a boat and out again. The worlds are kept in
`storyboard/data/worlds/sets`, about 20 MB each, and can be renamed and removed on the page. If everyone looks too
big or too small in one, the Size buttons change that.

What to expect of a world made from a picture:
- It takes 10 to 14 minutes on an M4 with 24 GB, nearly all of it the painting, and nothing else is made in
  that time. It can be stopped; once the picture is painted, trying again goes on from there.
- It is made from the shot's still picture, not from the second you paused. Whoever is in that picture stays in
  it, as part of the place.
- It was tried on three open places: an empty shore by day, an empty plain at night, and that plain with a planet
  pouring out paint. A room, or a picture full of characters, has not been tried. Water counts as ground. The
  movie's picture is sharper than what is painted round it, so its edge can be told when the camera turns, most of
  all in grass.
- It needs the Pictures kit, with the prompt reader that can look at a picture, and two more files from the Models
  page: the look-around helper (159 MB) and the distance model MoGe 2 (662 MB). Look at their licences first:
  the trained files of MoGe 2 are for non-commercial use.

Three characters are built so far: a Wellington (one alone, or the huddle of six that follows its leader on
springs and piles up when it stops), Randall, who waddles and flaps, and a beefcake, which hops, slides on its
belly, and stands on another one's head when it lands there, so they stack into towers. A movie's character is
played by the built one it is named or described like, and the page says so when someone in the shot has not
been built yet.

The page keeps the last minute of play as numbers, 60 times a second: where the camera was and how everyone
moved. **Save this play** stores that as one file in `storyboard/data/worlds/plays`. Filming a movie clip from a
saved play is a later stage and not built yet.

## What you need

- An Apple Silicon Mac. This was built and tested on one Mac mini (M4, 24 GB of memory). It has not been run
  on Intel Macs or Linux. For Windows there is a first, experimental version: see [Windows](#windows-experimental).
- 24 GB of memory or more. The video model runs right at that limit.
- About 65 GB of free disk space. A complete install measured 55 GB: 43 GB for the picture and video models,
  7 GB for the writing model and 5 GB for the engine and its tools. The rest is room to work. The extra kits
  are not counted in that: songs with singing is 10 GB more, the sounds of each shot 3.5 GB, the recorded drums
  0.2 GB, the narrator's voices 0.1 GB, the voice maker 2.2 GB to download and about 3.1 GB on disk.
- For music: a [Claude Code](https://claude.com/claude-code) sign-in (Claude composes) and Chrome, Chromium,
  Edge or Brave (one of them plays the score into an audio file, out of sight). Everything else works without them.

## Install

```bash
git clone https://github.com/lalomorales22/penguin-movie-studio.git
cd penguin-movie-studio
./setup.command
```

Or double-click `setup.command` in Finder. It installs what is missing and leaves the rest alone:
[Homebrew](https://brew.sh), ffmpeg, [LilyPond](https://lilypond.org), [uv](https://docs.astral.sh/uv/),
[Ollama](https://ollama.com), the picture and video engine ([ComfyUI](https://github.com/comfyanonymous/ComfyUI),
at the version this app was tested with) and, if you want music, Claude Code. `./setup.command --check` only
reports what is there.

Then double-click `Start Storyboard.command`. The app opens at http://127.0.0.1:8777. Go to **Models** and
download the kits (about 33 GB, a quarter of an hour on a fast connection), then press **Finish setting up
Fast video** on that page. The buttons on the other pages switch on as their kits arrive.

If you downloaded the ZIP from GitHub instead of using `git clone`, macOS may refuse to open the `.command`
files because they came from the internet. Either allow each one under System Settings → Privacy & Security
→ Open Anyway, or clear the mark for the whole folder once, in Terminal, from inside the folder:

```bash
xattr -dr com.apple.quarantine .
```

## Windows (experimental)

The app was built on a Mac, and so was its Windows version. GitHub's Windows machines install it on a fresh Windows and
try it after every change (the end of this section says what they try). They have no graphics card, though, so
nobody has made a picture or a video with it on Windows yet. If you try it, please
[open an issue](https://github.com/lalomorales22/penguin-movie-studio/issues) and say what happened and which
graphics card you have.

What you need: Windows 10 or 11, an NVIDIA graphics card with a current driver, and the same disk space as on a
Mac. The models were chosen for 24 GB of memory. A card with 24 GB should hold them; with 12 to 16 GB the engine
keeps part of each model in normal memory, which is slower (32 GB of normal memory is safer then). None of that
has been measured. Cards from AMD and Intel are not set up.

1. Get the folder: download
   [the ZIP](https://github.com/lalomorales22/penguin-movie-studio/archive/refs/heads/main.zip) and unpack it,
   or run `git clone https://github.com/lalomorales22/penguin-movie-studio.git`. A short path without accents,
   such as `C:\penguin-movie-studio`, avoids trouble.
2. Double-click `setup.bat`. It installs what is missing with winget (git, ffmpeg, uv, Ollama, the Microsoft
   Visual C++ runtime), downloads LilyPond into the app's own `tools` folder, gives the engine a Python of its
   own with the PyTorch build for NVIDIA cards and, if you want music, installs Claude Code. Windows may warn
   that the file came from the internet (choose More info, then Run anyway) and may ask for permission while
   things install. `setup.bat -Check` only reports what is there.
3. Double-click `Start Storyboard.bat`. From there everything is as described above: open **Models**, download
   the kits, press **Finish setting up Fast video**.

For an NVIDIA card older than the 20 series, ComfyUI asks for an older PyTorch build:
`setup.bat -TorchIndex cu126 -PythonVersion 3.12`.

What is checked on Windows, on GitHub's machines (the Actions tab shows the last run): `setup.bat` installs
what such a machine is missing, which is ffmpeg, uv, Ollama, LilyPond, the engine with its Python parts, and
Claude Code (git and the Visual C++ runtime are already on those machines). Then `windows/check.py` starts the
app on throw-away data and tries what needs no graphics card: the pages, LilyPond, turning a score into an audio
file in a hidden browser, joining clips with ffmpeg, a picture of your own as a character picture, keeping the PC
awake, starting the engine (on the processor), the MCP server for AI apps, the Worlds page (its files, which
shot a paused movie is in, a saved play, a world made by a stand-in that paints nothing), downloading a model file from
Hugging Face through the Models page, and stopping a download. Last, `Start Storyboard.bat` starts the app.

What is not checked: drawing pictures, making a world from one, filming clips, finishing Fast video, songs, the sounds of the shots,
the narrator (Ollama cannot speak on Windows yet), the voice maker (Apple silicon Macs only, so far),
writing a script, composing music (it needs your Claude sign-in), and how long anything takes.

## How long things take

Measured on a Mac mini (M4, 24 GB), at 832x480 for video:

| Job | Time |
| --- | --- |
| Script for a 30-second movie | under a minute |
| A character's picture, or a shot's picture | about 4 minutes |
| A shot's picture drawn from character pictures | about 5 minutes |
| A 5-second video (Fast) | about 11 minutes |
| A 5-second video (best quality) | several times longer |
| A 5-second video with LTX 2.5 (896x512, with lip sync) | about 15 minutes |
| Music for a short movie | about 2 minutes |
| A song with singing for a one-minute movie | about 2 and a half minutes |
| The sounds of the shots of a one-minute movie | about a minute and a half |
| Reading a movie's narration lines aloud | seconds |
| A three-second line in a voice of your own | about 20 seconds |
| Installing the voice maker (2.2 GB) | about 2 minutes on a fast connection |
| Joining the movie | seconds |
| A world to play in, made from a shot's picture | 10 to 14 minutes |

A 30-second movie (six 5-second shots) is about an hour and a half of work for the Mac, which is what Night
mode is for.

## Use it from an AI app (MCP)

`storyboard/mcp_server.py` lets an AI app that speaks MCP, the Model Context Protocol (Claude Desktop, Claude
Code, Cursor and others), make movies with the studio: write a movie from an idea or shot by shot, change shots
and characters, queue pictures and videos, look at the pictures that were made, and find the finished file. It
is a thin layer over the app's own web API, so everything still goes through the app's queue, one heavy job at
a time, exactly as when you press the buttons.

- The app has to be running (Start Storyboard). The MCP server never starts or stops it.
- It talks only to the app, on this computer, and to the AI app through its standard input and output. It opens
  no port of its own, and there is nothing to install: it is Python's standard library, run with the engine's
  Python like the app.
- It starts no heavy work while something else is at work: ComfyUI busy with work that is not the app's own (a
  film kit filming, or ComfyUI's own page), Blender rendering, a kit script from `storyboard/data/demos`, or a
  second ComfyUI; nor while memory is under pressure. It also waits half an hour after outside work in ComfyUI
  last ended and after ComfyUI crashed, and while Blender is open, unless you say nothing else is running. It
  says why. Work that only waits in the queue (paused, or Night mode before the night) is always allowed.
- Nothing is deleted without `confirm`, and a deleted movie goes to `storyboard/data/trash`. A voice is made only
  from your own voice, or from someone who said yes.

**Claude Desktop.** Settings → Developer → Edit Config opens `claude_desktop_config.json`
(`~/Library/Application Support/Claude/` on a Mac, `%APPDATA%\Claude\` on Windows). Add the server, with the
path of your own folder, then quit and reopen Claude Desktop. On a Mac:

```json
{
  "mcpServers": {
    "penguin-movie-studio": {
      "command": "/Users/you/penguin-movie-studio/ComfyUI/.venv/bin/python",
      "args": ["/Users/you/penguin-movie-studio/storyboard/mcp_server.py"]
    }
  }
}
```

On Windows:

```json
{
  "mcpServers": {
    "penguin-movie-studio": {
      "command": "C:\\penguin-movie-studio\\ComfyUI\\.venv\\Scripts\\python.exe",
      "args": ["C:\\penguin-movie-studio\\storyboard\\mcp_server.py"]
    }
  }
}
```

**Claude Code.** On a Mac (with `--scope user` after `add`, it is there in every project, not only this one):

```bash
claude mcp add penguin-movie-studio -- /Users/you/penguin-movie-studio/ComfyUI/.venv/bin/python /Users/you/penguin-movie-studio/storyboard/mcp_server.py
```

On Windows, in Command Prompt:

```bat
claude mcp add penguin-movie-studio -- C:\penguin-movie-studio\ComfyUI\.venv\Scripts\python.exe C:\penguin-movie-studio\storyboard\mcp_server.py
```

Other apps take the same command and arguments. If the app runs on another port, give the server
`STORYBOARD_URL` (in the JSON: `"env": {"STORYBOARD_URL": "http://127.0.0.1:8790"}`; for Claude Code:
`-e STORYBOARD_URL=http://127.0.0.1:8790`). `STORYBOARD_DATA` does the same for a data folder that is not
`storyboard/data`, so that it can say where the finished files are.

| Tool | What it does |
| --- | --- |
| `studio_status` | What the studio is doing: the queue, the job being made, what waits, what failed, whether heavy work may start now (and what else is at work if not), what is installed. |
| `set_queue_mode` | Now, Night mode (with its hours) or paused. |
| `list_movies`, `get_movie` | Every movie; one movie in full: its settings, characters, shots, jobs and finished file. |
| `make_movie_from_idea` | A new movie written by the script writer from an idea, or a music video cut to your own song. |
| `create_movie` | A new movie written by the AI app itself: its look, characters and shots. |
| `change_movie`, `change_shot`, `change_character` | A movie's settings; one shot (or add, move, carry on or delete one); one character (or add one, or draw a new picture). |
| `make` | Queue pictures, videos, character pictures, narration, sounds, music, the finished movie, or everything. |
| `manage_queue` | Cancel or retry a job, or move it to the front; or all of a movie's jobs. |
| `look_at_picture` | A shot's picture, the frame it starts from, the picture with its words, frames of its video, or a character's picture, as small JPEGs the AI can see. |
| `characters_gallery` | Search the Characters gallery, and copy a character into a movie. |
| `voices` | The narrator voices and your own; make one from a recording (only your own voice, or with the speaker's yes). |
| `soundtrack` | A music file under the movie, your song made into a music video, or a piece from the Music studio. |
| `finished_movie` | Where the finished file is; put it together again; a picture book. |
| `delete_movie` | Move a movie to the trash, only with confirm. |

Run with the engine's Python, `storyboard/mcp_server.py --self-test` tries the server without the app, and
`storyboard/mcp_check.py` tries every tool on a throwaway copy of the app with stand-in engines: nothing is drawn
or filmed for real, and the app you use is not touched.

## What goes online

- **Model downloads.** The Models page downloads from Hugging Face, and the script writer's model from Ollama's
  library, when you press a download button.
- **Composing.** Music is written by Claude through your own Claude Code sign-in. For a movie, the app sends
  the length, the tempo and a few mood words per shot (written by the local model: "quiet, curious, slow"),
  plus anything you type in the music note. The script itself is not sent. In the Music studio, what you type
  to Claude and the score you are working on are sent, as in any chat with Claude.
- **Instrument sounds.** The sampled instruments (about 310 MB for all 128) come from `gleitz.github.io`,
  as a kit. Claude is only offered the instruments that are on your computer. The recorded drums (136 MB) come
  from two repositories on GitHub, also as a kit.
- **The voice maker.** Its kit downloads, when you press its button: a Python of its own (python-build-standalone,
  through uv), Seed-VC's program from GitHub (64 files of one fixed version, each checked against GitHub's list),
  the Python packages it needs from pypi.org (each at a fixed version), and four models from Hugging Face (each at
  a fixed revision). After that it works offline: your recordings and your voices never leave the computer.

- **The song tools.** The first time a song or voiceover is listened to, the song tools set themselves up: their
  Python packages from pypi.org (each at a fixed version, through uv), Demucs's htdemucs model from Meta's
  server, and Whisper large-v3-turbo from Hugging Face. About 2 GB, once. After that, listening works offline:
  your song never leaves the computer.

- **AI apps.** The MCP server itself sends nothing anywhere: it talks only to the app on your computer. What it
  hands to an AI app (a movie's words, and the pictures `look_at_picture` shows) goes wherever that AI app sends
  its conversations: Claude Desktop and Claude Code, for example, send them to Anthropic.

A song with singing and the sounds of each shot are made entirely on your computer: the words and the
descriptions are written by the local writing model, and nothing about them is sent anywhere. The narrator
speaks on your computer as well: the lines never leave it.

The app listens on `127.0.0.1` only, so other devices on your network cannot reach it. Sheet-music files can
run code, so do not expose it to a network.

## Where things are

| Path | What it is |
| --- | --- |
| `storyboard/app.py` | The app: the web server, the projects, the queue, Night mode, and the conversations with ComfyUI and Ollama. |
| `storyboard/index.html` | The Movies page. |
| `storyboard/music.py`, `storyboard/music/` | The Music section: engraving, composing, the gallery, audio files, and the studio pages. |
| `storyboard/percussion.py` | The recorded drums: fetches the recordings and cuts them into the sounds the studio plays. |
| `storyboard/voices.py` | The narrator and the characters' voices: asks the voice model for a spoken line, evens out its loudness, and lays the lines on one track (a line a clip was filmed to starts exactly where the mouth expects it). Also your own recordings and your own voices, and the conversation with the voice maker. |
| `storyboard/voice_engine.py` | The voice maker's own program: it runs in the voice maker's Python, not the app's, and turns a line into one of your voices with Seed-VC. It also lists exactly what the voice maker's kit installs. |
| `voice-engine/` | The voice maker once its kit is installed: its Python, Seed-VC and its models. Not in the repository. Your voices themselves are kept in `storyboard/data/voices/mine`. |
| `storyboard/songs.py`, `storyboard/song_worker.py` | Your own song or voiceover made into shots: sets up the song tools, listens (the worker runs in the song tools' own Python), and cuts the song into shots to the frame. |
| `song-engine/` | The song tools once they are set up: their Python, Demucs and Whisper. Not in the repository. |
| `storyboard/captions.py` | Words on the movie: draws captions and titles, times them to the shots and the narrator, and writes the .srt file. |
| `storyboard/scenes.py` | Carrying a scene on from one shot into the next: drops the doubled frame at the join and keeps the light steady. |
| `storyboard/models.py`, `storyboard/models.html` | The Models section: kits, the downloader, and which file each job uses. |
| `storyboard/gallery.py`, `storyboard/characters.html` | The Characters section: every character with a picture, from every movie, and copying one into another movie. Stars are kept in `storyboard/data/gallery.json`. |
| `storyboard/worlds.py`, `storyboard/worlds.html` | The Worlds section: the page, which shot a paused second of a movie is and who is in it, the saved plays (kept in `storyboard/data/worlds/plays`), and the job that makes a world from a shot's picture (kept in `storyboard/data/worlds/sets`). |
| `storyboard/world_maker.py` | The steps before and after the painting, run with the engine's Python: puts the shot's picture on an all-round canvas, finds it again in the painted one, lays the sharp picture back in, and works out the distances with MoGe 2 (with ComfyUI's code for it, outside ComfyUI). |
| `storyboard/worlds/` | What the Worlds page plays with: `play.js` (the keys, the camera, the 60 steps a second, the record of a play), `world.js` (builds a place from its data), `set.js` (opens a world made from a picture: how it is drawn, where the ground is and what stands in the way), `cast.js` (the built characters and how each one moves), `plain.json` (the plain, as data: ground, sky, floating globes, where everyone starts) and `paint/` (small crops of the author's own paintings, the paint on the characters). |
| `storyboard/mcp_server.py`, `storyboard/mcp_check.py` | The MCP server for AI apps (see [Use it from an AI app](#use-it-from-an-ai-app-mcp)), and its check of every tool on a throwaway copy of the app. |
| `storyboard/comfy_nodes/` | Two small ComfyUI nodes the app installs: one for GGUF prompt readers, one that turns generated audio into sound. |
| `setup.command`, `Start Storyboard.command` | The installer and the launcher. |
| `setup.bat`, `Start Storyboard.bat`, `windows/` | The same two for Windows (experimental), the scripts they run, and `windows/check.py`, which tries the app without a graphics card. |
| `Start ComfyUI.command` | Opens the engine's own interface, if you are curious. The app never needs it. |
| `ComfyUI/` | The engine, put there by setup. Never committed. |
| `storyboard/data/` | Your projects, movies, music, settings and downloaded sounds. Never committed. |

The server is Python's standard library, run by the Python that setup installs for ComfyUI. There is nothing
to `pip install` for the app itself.

## Good to know

- The video model makes at most 5 seconds in one go. Longer shots are made in 5-second parts, each starting on
  the last frame of the one before, and joined.
- A scene carried on with Continue this scene keeps the light it starts with: the fast video model lets a clip
  grow a little brighter and paler toward its end, and without that each further shot would add to it. A
  box on the new shot switches this off for a scene whose light is meant to change. The join is clean, but
  the movement starts afresh in each shot, and over several shots in a row a face can slowly change.
- Captions and titles are drawn onto the movie when it is put together, so changing them does not film
  anything again. They need the Pillow package, which comes with the engine's Python.
- Character pictures keep distinctive characters very close from shot to shot. The video model can still let
  a character drift during a clip.
- The Fast video kit finishes with one step on your own Mac (about 10 GB is written) the first time.
- How the music sounds was set by measuring recordings (loudness over time, tone, width), not by ear, so the
  balance between instruments is a starting point. The knobs on the Sound desk are there to change it.
- The narrator is new, and so far for Apple silicon Macs only. Its voices come from a small model called Phonon
  (made by Gradium, English, Apache 2.0) that Ollama downloads and runs; Ollama has to be version 0.40.9 or newer.
  The voice is good for calm narration. Write numbers and initials the way they are said if it stumbles on them.
  The same voices speak the characters' lines ("Spoken by" on a shot).
  A line that takes longer to say than its shot lasts runs on into the next shot, and the page tells you so.
  How far the music dips was set by measurement (11 dB under a spoken line, less or more if you choose), not by
  ear. A larger voice model that can be given a voice described in words, or copy one from a short recording
  (Qwen3-TTS, Apache 2.0), would fit behind the same few functions in `storyboard/voices.py`; it needs a Python
  environment of its own and a few gigabytes, and is not built in.
- Lip sync is new. It works best on a close-up of a face turned toward the camera: at the size LTX films here
  (896x512) the mouth of someone seen full length is a few pixels wide, and a big beard or mustache can hide it
  altogether. The video model moves the mouth a little ahead of the words (0.17 seconds in the middle over 28
  clips), so the movie plays a line its clip was filmed to 0.12 seconds earlier than the model heard it.
  With several characters in a shot, the first one in its Who box is the one who speaks, and the video model can
  still move the wrong mouth; film it again, or leave only the speaker in the Who box. LTX sometimes writes
  made-up subtitles into a clip in which someone speaks, more so when the words it is given name them: it films
  here without a list of things to leave out, so "no subtitles" in a project's look asks for subtitles. The app
  therefore leaves the "no ..." parts of the look out of what it gives LTX. If a clip still has words on it, make
  it again. A line a clip was filmed to plays a third of a second into its shot. If the line before is still being said
  then, the two are heard together instead of the new one waiting. A line read again after its clip was filmed
  no longer fits the mouth, and the shot says so. The Wan models cannot listen to a line, so with them a shot is
  filmed as before.
- Your own voices are new. A line you record, or a sound file you drop on a shot, is tidied like every line read
  aloud (the rumble under 60 Hz taken out, the silence cut off both ends, brought to the same loudness) and kept
  up to a minute long. A voice is made from 10 to 30 seconds of speech. The voice maker is Seed-VC run the way
  the Toon House app runs it: its speech model, 25 steps, half precision, on the Mac's graphics. It keeps the
  timing of what it is given, so a line you recorded and then turned into one of your voices still fits a clip
  filmed to it. A typed line in one of your voices is read first by a narrator voice and then turned; the
  narrator voice nearest the pitch of yours is chosen for you, and Your voices… lets you choose another. On a
  Mac with 24 GB a three-second line took 16 seconds, 20 with the voice maker starting (the very first line
  after installing, 32). It uses about 4 GB of memory while it works, and steps aside, its memory handed back,
  before any picture, video or music job and after a minute with nothing to do. Installing it took two minutes
  on a fast connection.
  Each turning comes out a little different: Again on the shot makes another take. In a test on a close-up, a
  recorded line ("Hello there. This is my own line, in my own voice.") was filmed with LTX 2.5 in 14 minutes:
  the lips opened on the words, closed for the m of each "my" and in the two pauses, about a quarter of a second
  early as with any line, and the same line turned into a voice of yours kept both pauses within a hundredth of
  a second, so it fits the clip. How the voices sound was checked by measurement (length, loudness, pitch), not
  by ear.
- Every clip and every finished movie has the video model in its file name (for example
  `Pip_LTX-2.5_20261203_101500.mp4`). A movie whose clips were filmed by different models is brought to one size
  when it is joined.
- Songs with singing and the sounds of each shot are new. Both ran on the test Mac, from the first word to the
  finished movie, and what they made was checked by measurement (length, loudness, where the energy sits), which
  says a rain sound is a rain sound but not whether a song is a good one. The words of a song and the
  descriptions of the sounds are written by the local writing model; every shot has a box where you can say
  what is heard there yourself.
- On a Mac, ComfyUI runs the audio decoder of the sound-effects model in a number format in which it gives
  noise. The app's own node (`storyboard/comfy_nodes/storyboard_audio.py`) decodes in another, and the sounds
  come out right. If you drive that model from ComfyUI's own pages on a Mac, you will meet this.
- The recorded drums were balanced the same way as everything else here: by measurement against the drums the
  app makes itself.
- A first install was tested from a fresh copy of this repository: setup, every kit downloaded through the
  Models page, the Fast video step, then a one-minute movie with music. That test ran on a Mac that already
  had Homebrew, ffmpeg, LilyPond, uv, Ollama and Claude Code, so the parts of setup that install those have
  not been run. Reports and fixes are welcome.

## Licences and credits

The app itself is under the [MIT licence](LICENSE). It installs and drives other people's work, each under
its own terms:

- [ComfyUI](https://github.com/comfyanonymous/ComfyUI) (GPL-3.0) is the picture and video engine. Setup
  downloads it; it is not part of this repository.
- [Seed-VC](https://github.com/Plachtaa/seed-vc) by Plachtaa (GPL-3.0) is the voice maker. Its kit installs it as
  a program of its own in `voice-engine/`, with a Python of its own; the app only sends it sound files and gets
  sound files back. It is not part of this repository. Its speech model is under GPL-3.0 too, and it uses Whisper
  small (OpenAI, Apache 2.0), BigVGAN (NVIDIA, MIT) and CAM++ (FunASR, Apache 2.0).
- The models are downloaded by you from their publishers on Hugging Face and are under their own licences.
  Read them before you use what you make commercially. In particular, the Qwen-Image 2.1 files are published
  under a research licence.
- Music engraving by [LilyPond](https://lilypond.org).
- Grand piano: Salamander Grand Piano by Alexander Holm, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
  See `storyboard/music/samples/README.md`.
- The 128 instruments: FluidR3 GM soundfont by Frank Wen (MIT licence), as packaged by
  [midi-js-soundfonts](https://github.com/gleitz/midi-js-soundfonts).
- Recorded drums and percussion (an extra kit), from two sources. The drum kits: FluidR3 Mono GM, the sound set
  [MuseScore 3](https://github.com/musescore/MuseScore/tree/3.x/share/sound) came with, MIT licence. FluidR3 by
  Frank Wen, copyright 2000-2002 and 2008; mono conversion (FluidR3Mono) by Michael Cowgill, copyright 2014-17;
  temple blocks by Ethan Winer, copyright 2002; drumline percussion by Michael Schorsch, copyright 2016. The
  orchestral and hand percussion: [VSCO 2 Community Edition](https://github.com/sgossner/VSCO-2-CE) by
  Versilian Studios, CC0 (public domain).
- The song tools, set up the first time a song is listened to: [Demucs](https://github.com/facebookresearch/demucs)
  by Meta (MIT, its htdemucs model too) and [Whisper](https://huggingface.co/openai/whisper-large-v3-turbo) by OpenAI
  (MIT), run with PyTorch and Transformers. They are installed in `song-engine/`, not in this repository.
- Songs with singing (an extra kit): [ACE-Step 1.5](https://huggingface.co/ACE-Step/Ace-Step1.5), Apache 2.0.
- The sounds of each shot (an extra kit): Stable Audio 3 by Stability AI, under the
  [Stability AI Community License](https://stability.ai/community-license): free for personal use, and
  commercial use needs a (free) registration with Stability AI. Powered by Stability AI.
- Worlds made from a movie's picture (two extra files): the
  [look-around helper](https://huggingface.co/nomadoor/qwen-image-2.1-360-panorama-outpaint-lora) by nomadoor for
  Qwen-Image 2.1, under the Qwen Research licence, and [MoGe 2](https://github.com/microsoft/MoGe) by Microsoft for
  the distances, as packaged for ComfyUI by [Comfy-Org](https://huggingface.co/Comfy-Org/MoGe). Microsoft publishes
  MoGe's trained files under CC BY-NC-SA 4.0, for non-commercial use; the ComfyUI copy is labelled MIT.
- The penguin on the Models page and everything in the Worlds section are drawn with
  [three.js](https://threejs.org) (MIT licence), bundled in `storyboard/vendor/`.

This project is not affiliated with Hugging Face, Anthropic, Ollama or the makers of the models.
