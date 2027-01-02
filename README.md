# radjyes

Radio [@djayers](https://www.youtube.com/@djayers): a web radio station that plays
audio from a YouTube channel.

It downloads videos in random order with yt-dlp, and keeps the audio of the ones that
sound like music. From those it makes one continuous MP3 stream: pieces of tracks, from a
few seconds to a few minutes long, mixed in time with each other and joined with dub
echoes, filter sweeps, scratches and so on. Everybody listening hears the same thing at
the same time.

Listen at <https://danny.ayers.name/radio/>. The source is at
<https://github.com/danja/radjyes>, which the player page links to at the bottom.

## Running

You need [uv](https://docs.astral.sh/uv/), and ffmpeg with the rubberband filter, which
Debian and Ubuntu's has. yt-dlp, and the deno runtime it uses for YouTube, are
installed into the project.

```sh
uv sync
uv run radjyes run
```

Then open <http://127.0.0.1:8090/>. The first track takes a few seconds to arrive.

| Address       | What it is                                         |
| ------------- | -------------------------------------------------- |
| `/`           | Player page                                        |
| `/stream.mp3` | The stream itself, for VLC and the like            |
| `/api/status` | Now playing, history, library size, listener count |
| `/api/click`  | Where the page reports clicks on its links         |

To stock up the library by hand, for instance with 20 tracks:

```sh
uv run radjyes fetch 20
```

Settings are in `radjyes.toml`. Restart the station after changing them.

### Pieces

The station plays pieces of tracks, from random places in them, one after another. They
last from a few seconds to a few minutes, with no pattern to it. About half are under 15
seconds, and one in six is over a minute. `piece_seconds` sets the shortest and the
longest.

About half are cut straight in, and the rest are blended quickly or faded in slowly. They
start on a beat where the track has one, and avoid starting or ending with a very quiet
passage where possible. Each comes from a track that hasn't been heard for a while.

Some pieces of up to 30 seconds are altered: reversed, played at half speed and an octave
down, started with a stutter, or given an echo. The stutter and the echo keep time with
the beat. `treated_pieces` sets how many, from `0` to `1`. Some also have a piece of
another track playing on top, with the beats together where the tempos allow.
`layered_pieces` sets how many of those there are. The player page names only the first of
the two.

On a server, all of these are in `deploy/server.toml`.

### Transition effects

`transition_effects` sets how many transitions get an effect, from `0` to `1`. The rest
are plain cuts and fades. The effects keep time with the beat of the outgoing track, or
with the next one's if that has none.

| Effect       | What happens                                                       |
| ------------ | ------------------------------------------------------------------ |
| Dub echo     | The last beat goes round a tape loop, duller each time, over the next track |
| Filter sweep | One track is filtered away as the other emerges from the opposite end |
| Bass swap    | Both play, but the bass changes hands halfway                      |
| Tape stop    | The track grinds to a halt, and the next one drops in              |
| Backspin     | The record is pulled back, fast at first                           |
| Loop roll    | The same scrap repeats, shorter and shorter                        |
| Chops        | The crossfader is thrown from side to side                         |
| Freeze       | The last moment becomes a drone, and dissolves over the next track |
| Scratch      | The next record is scratched in time, and then let go              |

The tape stop, backspin and loop roll can also be thrown into the dub echo.

The same one never comes up twice running. Dub echoes and filter sweeps come up twice as
often as the others. To change that, see
`TRANSITION_WEIGHTS` in `programme.py`.

### Clicks

When somebody clicks the link to a track on the page, the station counts it. Tracks that
get more clicks than is usual for the number of times they have been played are played
more often. This builds up gradually, to at most `click_boost` times as often. Tracks
without any clicks still get their turn.

To see the scores on the server:

```sh
ssh server 'cd radjyes && .venv/bin/radjyes --config deploy/server.toml clicks'
```

Clicks are kept in `data/library.db`, with the time and which part of the track was
heard, but nothing about who clicked. Only tracks that the page is showing are counted,
and each of them at most once a minute.

### Beat matching

Each track is analysed for a steady tempo. Where the next track's tempo is within 6%
of the current one (or of half or double it), it is played at the current tempo and
the beats are lined up during the crossfade. Over the next 20 seconds it eases back to
its own tempo. Short pieces are over too soon for that, so they keep the tempo they
came in with. Tracks that don't match are crossfaded as they are, and the choice of the
next track leans towards ones that do.

Set `max_tempo_change_percent` to allow more or less, or to 0 to turn it off.

### Even loudness

Every track is brought to about the same loudness, -18 LUFS, by turning it up or down as
a whole. Quiet tracks with high peaks are turned up through a limiter, and only so far.
Set `target_loudness` to change the level, or to 0 to leave tracks as they are.

### Only music

Each download is scored by how much it sounds like music, and rejected if the score is
too low. Rejected files are deleted, and not downloaded again. To see them:

```sh
uv run radjyes rejected
```

If something was rejected by mistake, add its video id to `accept` in `radjyes.toml`.
Unaccompanied singing is a known weak spot.

After changing `min_music`, check the existing library again with
`uv run radjyes recheck`. This deletes the tracks that fail.

The scoring uses Google's YAMNet model (4 MB), downloaded on first use to
`data/models`.

### Over Tailscale

The station only listens on localhost. Tailscale makes it available to your
tailnet, over HTTPS on port 8443:

```sh
tailscale serve --bg --https=8443 http://127.0.0.1:8090
```

This setting survives reboots. To remove it: `tailscale serve --https=8443 off`.

### Running as a service

`deploy/radjyes.service` assumes that the project is in `~/github/radjyes`.

```sh
systemctl --user enable --now ~/github/radjyes/deploy/radjyes.service
journalctl --user -u radjyes -f
```

To keep it running while you are logged out: `loginctl enable-linger`.

### Playing on a server

YouTube tends to refuse downloads to servers, so a station on a server needs its tracks
copied from a machine at home. Each connects to the other only while copying, and
either carries on without the other.

On the server, with ffmpeg and uv installed and the project in `~/radjyes`:

```sh
cd ~/radjyes && uv sync --no-dev
systemctl --user enable --now ~/radjyes/deploy/radjyes-server.service
sudo loginctl enable-linger $USER
```

Its settings are in `deploy/server.toml`, which turns downloading off. New tracks are
noticed whenever the next one is chosen.

At home, set where to copy to in `radjyes.toml`:

```toml
copy_to = "server:radjyes/data/tracks"
```

There is no need to run a station there too. This gathers tracks without playing them:

```sh
systemctl --user enable --now ~/github/radjyes/deploy/radjyes-gather.service
journalctl --user -u radjyes-gather -f
```

Use either this or `radjyes.service`, not both, as each of them downloads. Only the
machine at home needs restarting after changes to the settings for downloads.

Each new track is then copied over SSH, which needs a key that works without a
password. If the server can't be reached, it is tried again after the next download.
To copy everything at once, run `uv run radjyes copy`.

Nothing is ever deleted from the server. To remove a track there, delete its audio file
and the `.json` file beside it, at home as well or it will be copied again.

#### Making it public

With nginx, the radio can be at `/radio/` on an existing site:

1. Copy `deploy/nginx/radjyes-limits.conf` to `/etc/nginx/conf.d/` and
   `deploy/nginx/radjyes.conf` to `/etc/nginx/snippets/`.
2. Add `include snippets/radjyes.conf;` to the site's `server` block.
3. Run `sudo nginx -t && sudo systemctl reload nginx`.

Each address can have 4 streams at once. The total is `max_listeners` in
`deploy/server.toml`. At 192 kbps, every listener takes about 2 GB a day if they listen
nonstop.

#### Updating the server

Push the changes from home, then run this there. On the server itself, run what is in
the quotes as the user that owns the project, not as root.

```sh
ssh server 'cd radjyes && git pull && ~/.local/bin/uv sync --no-dev && systemctl --user restart radjyes-server'
```

This interrupts the stream for a few seconds. The tracks and the database are not in
git, so they stay as they are. To see how it is getting on:

```sh
ssh server 'journalctl --user -u radjyes-server -n 20'
```

### When downloads stop working

YouTube changes often, and yt-dlp has to keep up. Update it, then restart the
station:

```sh
uv lock --upgrade-package yt-dlp && uv sync
```

## Files

Downloads go in `data/tracks`, named by title and video id, for example
`slow-gel_TG4ajWYB0CM.opus`. They are kept in the format YouTube supplies, without
re-encoding.

Beside each is a `.json` file with its title, length, beats and loudness, so that the
directory can be copied to another machine and played there.

`data/library.db` records what has been downloaded, played, rejected or failed.
If you delete a track's file it is forgotten at the next restart, and may be
downloaded again. Don't rename the files, as that looks like a deletion.

## How it fits together

```
youtube -> fetcher -> checks -> library -> programme (selector, cues) -> mixer -> station -> hub -> web
```

| Module        | Job                                                         |
| ------------- | ----------------------------------------------------------- |
| `youtube.py`  | Lists the channel and downloads audio, using yt-dlp         |
| `fetcher.py`  | Decides when and what to download                           |
| `checks.py`   | Accepts or rejects each download                            |
| `music.py`    | Scores how much a track sounds like music                   |
| `beats.py`    | Finds tempo and beats                                       |
| `copier.py`   | Copies tracks to another machine                            |
| `loudness.py` | Measures loudness, and works out how much to adjust it      |
| `library.py`  | Keeps the files and the database                            |
| `selector.py` | Chooses the next track, favouring those not heard lately    |
| `popularity.py`| Counts clicks, and works out how much to favour tracks    |
| `programme.py`| Decides what to play, and for how long                      |
| `cues.py`     | Finds good pieces of a track                                |
| `treatments.py`| Reverses, slows, stutters and echoes pieces                |
| `transitions.py`| Makes the effects that lead from one track to the next    |
| `tempo.py`    | Describes how a track's speed changes as it plays           |
| `mixer.py`    | Beat matches and crossfades tracks into continuous audio    |
| `audio.py`    | Runs ffmpeg for probing, decoding and encoding              |
| `station.py`  | Feeds the mixer's output to the encoder in real time        |
| `hub.py`      | Copies the encoded stream to each listener                  |
| `web.py`      | Serves the page, status and stream                          |
| `cli.py`      | Wires all of these together                                 |

### Extending it

Planned features are in [TODO.md](TODO.md).

**Another check on downloads.** Write a class with a `check(track)` method that raises
`Rejected`, and add it to `make_checks()` in `cli.py`.

**Another way of mixing.** Extend `DjMixer` in `mixer.py`, or write another mixer and
use it in `make_mixer()` in `cli.py`. A mixer pulls cues whenever it likes and yields
audio, all of it 48 kHz stereo 32 bit float.

**Another transition effect.** Add it to `Transition` in `transitions.py`. It gets the end
of one track and the start of the next as arrays of samples.

**Another treatment for pieces.** Add it to `Treatment` in `treatments.py`, as ffmpeg
filters. The programme picks from all that are there.

**Another kind of programme.** See `programme.py`, which yields cues: a track, which part
of it to play, and how long to fade it in.

## Tests

```sh
uv run pytest
```
