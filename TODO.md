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
- [x] **Short sections.** Option to play a random section of a track, say 10 seconds,
      before transitioning to another one (`section_seconds` in `radjyes.toml`).
- [x] **Tempo adjustment** towards the current track, without changing the pitch.
- [x] **Beat matching** during a transition.
  - [ ] Line up whole bars, not just beats. This needs the first beat of each bar.
  - [x] Ease the tempo back to normal after a transition.
- [x] **Even loudness** between tracks.
- [x] **Choose tracks that go together**, by leaning towards a similar tempo.

### Ideas, not decided

- [ ] Mix whole tracks and short sections, for instance a burst of sections between
      full tracks.
- [ ] Other transitions: cuts on the beat, filter sweeps, echo out.

## Station

- [ ] Try the player page on an actual phone. It works in desktop Chromium, including at
      phone size.
- [ ] Decide whether to include Shorts (`tabs` in `radjyes.toml`).
- [ ] Decide whether to keep the station on while logged out (`loginctl enable-linger`).
- [ ] **Move the station to the server** ("Playing on a server" in the README).
  - [x] Copy finished tracks across, and play them there without downloading.
  - [x] Install it on the server, and set `copy_to` at home.
  - [ ] Decide between public and tailnet only. Public needs an nginx site and a
        certificate, and some tracks are covers that may need a licence.
