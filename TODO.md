# TODO

Planned features and tasks. The README describes the modules mentioned here.

## Library

- [x] **Check that a download is actually music**, by listening to it (`music.py`).
  - [ ] Recognise unaccompanied singing, which scores like talk.
- [x] **Analyse tracks for tempo** and beat positions (`beats.py`).
  - [ ] Follow tracks whose tempo drifts, such as ones played by hand. They currently
        count as having no beat.
  - [ ] Find the first beat of each bar. Looking for the beat where the sound changes
        most doesn't work: it is consistent within a track, but matched where the track
        starts in only 3 of 10 cases. It probably needs a trained model.

## DJ mixing

These build on `DjMixer` in `mixer.py`.

- [x] **Crossfade** between tracks, in place of playing them end to end.
- [x] **Pieces of tracks**, from a few seconds to a few minutes long, with cuts on the beat,
      quick blends and slow fades.
  - [x] Treat some of them: reversed, at half speed, stuttering, or with an echo.
  - [x] Layer one on top of another, with the beats together.
- [x] **Transition effects**, in time with the beat: dub echo, filter sweep, bass swap, tape
      stop, backspin, loop roll, chops, freeze and scratch.
- [x] **Tempo adjustment** towards the current track, without changing the pitch.
- [x] **Beat matching** during a transition.
  - [ ] Line up whole bars, not just beats. This needs the first beat of each bar.
  - [x] Ease the tempo back to normal after a transition.
- [x] **Even loudness** between tracks.
- [x] **Choose tracks that go together**, by leaning towards a similar tempo.

### Ideas, not decided

- [ ] Name both tracks on the player page when two are layered.

## Station

- [ ] Try the player page on an actual phone. It works in desktop Chromium, including at
      phone size.
- [ ] Decide whether to include Shorts (`tabs` in `radjyes.toml`).
- [ ] Decide whether to keep gathering tracks at home while logged out
      (`loginctl enable-linger`).
- [x] **Move the station to the server**, copying finished tracks across.
- [x] **Make it public**, at <https://danny.ayers.name/radio/>.
  - [ ] A way to keep chosen tracks off the public station, such as covers that may need
        a licence.
- [x] **Count clicks** on the page's links, and play those tracks more often.
  - [ ] Return to the parts of tracks that were playing when they were clicked. This is
        already being saved.
