# Antigravity Setup Prompt (Copy & Paste)

Send this prompt to your friend to paste directly into **Antigravity** on their Mac:

---

> Clone `https://github.com/MunasheChitima/reel-studio.git` into `~/reel-studio`, read `~/reel-studio/AGENTS.md` and `~/reel-studio/skills/copy-reel/SKILL.md` first (they contain the operating manual and hard-won editing/technical lessons), and set up **Reel Studio** for me on my Mac:
> 1. Check that `ffmpeg` and `python3` are installed (install `ffmpeg` via Homebrew if missing).
> 2. Create `.venv` inside `~/reel-studio` and install `requirements.txt`.
> 3. Ask me for:
>    - the folder path of my video footage, and
>    - (optional) a reference reel `.mp4` or music track (`.mp3` / `.wav`) I want to match.
> 4. Run `.venv/bin/python studio/scan.py "<my footage folder>"` and (if I gave a reference/music file) `.venv/bin/python studio/reference.py "<my reference or music>"`.
> 5. Start `./start.sh` in the background and open `http://localhost:4106` so I can scrub my full clips, tag Hero moments, frame them in 9:16, arrange the beat-synced timeline, and render my final 1080×1920 MP4.
> 6. Follow the lessons in `AGENTS.md` whenever you help me scout shots, clone reference reels, balance audio, or share the UI over a tunnel.
