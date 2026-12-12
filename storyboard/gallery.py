"""The character gallery: every character that has a picture, from every movie, on one page (/characters).

A character from the gallery goes into another movie with its name, its description, its picture and its own
voice (a voice and how high or low it is). The copy belongs to that movie from then on: changing it there leaves the
first movie alone. A character that was copied into several movies unchanged shows once, with the movies it is in. A
star keeps a favourite at the top; stars are kept in the data folder's gallery.json.

Standard library only.
"""

import hashlib
import json
import os
import threading
from pathlib import Path

MOST_IN_A_MOVIE = 20   # the project page keeps at most 20 characters (app.merge_cast)


class Gallery:
    def __init__(self, P, lock, data, media_dir, save_project, set_ref, new_id, voice_label=None):
        self.P, self.lock, self.media_dir = P, lock, media_dir
        self.voice_label = voice_label or (lambda voice, pitch: voice)   # what a voice is called on the page
        self.save_project, self.set_ref, self.new_id = save_project, set_ref, new_id
        self.file = Path(data) / "gallery.json"
        self.stars_lock = threading.Lock()
        self.hashes = {}   # (file, size, mtime) -> the picture's fingerprint, so each picture is read only once

    # ------------------------------------------------------------------ reading
    def fingerprint(self, f):
        st = f.stat()
        key = (str(f), st.st_size, st.st_mtime_ns)
        if key not in self.hashes:
            h = hashlib.sha1()
            with open(f, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            self.hashes[key] = h.hexdigest()
        return self.hashes[key]

    def card_id(self, name, look, picture, voice="", pitch=1.0):
        """The same for every unchanged copy of a character, so a star stays on it wherever it was copied. A character
        without a voice keeps the id it had before characters had voices."""
        said = f"\n{voice}\n{pitch:g}" if voice else ""
        return hashlib.sha1(f"{name.strip().lower()}\n{look.strip()}\n{picture}{said}".encode()).hexdigest()[:16]

    @staticmethod
    def voice_of(c):
        try:
            pitch = float(c.get("pitch") or 1.0)
        except (TypeError, ValueError):
            pitch = 1.0
        return (c.get("voice") or "", pitch if c.get("voice") else 1.0)

    def cards(self):
        """Every character with a picture, newest movie first; unchanged copies are one card."""
        with self.lock:
            movies = sorted(((p["id"], p.get("name") or "Untitled", p.get("created") or 0,
                              [dict(c) for c in p.get("cast") or []]) for p in self.P.values()),
                            key=lambda m: -m[2])
        out, by_id = [], {}
        for pid, pname, created, cast in movies:
            for c in cast:
                ref, name = c.get("ref"), (c.get("name") or "").strip()
                if not ref or not name:
                    continue
                f = self.media_dir(pid) / ref
                try:
                    pic = self.fingerprint(f)
                except OSError:            # the picture file is gone
                    continue
                voice, pitch = self.voice_of(c)
                cid = self.card_id(name, c.get("look") or "", pic, voice, pitch)
                card = by_id.get(cid)
                if card is None:           # the newest copy is the one shown and the one copied
                    card = {"id": cid, "name": name, "look": (c.get("look") or "").strip(),
                            "picture": f"/media/{pid}/{ref}", "from": [pid, c["id"]], "made": created, "movies": [],
                            "voice": voice, "pitch": pitch, "voice_name": self.voice_label(voice, pitch) if voice else ""}
                    by_id[cid] = card
                    out.append(card)
                if not any(m["id"] == pid for m in card["movies"]):
                    card["movies"].append({"id": pid, "name": pname})
        stars = self.stars()
        for card in out:
            card["star"] = card["id"] in stars
        out.sort(key=lambda c: (not c["star"], -c["made"]))   # favourites first, then the newest
        return out

    def view(self):
        """What the page needs: the cards, and the movies a character can be added to (with who is in each)."""
        cards = self.cards()
        with self.lock:
            movies = [{"id": p["id"], "name": p.get("name") or "Untitled",
                       "cast": [(c.get("name") or "").strip() for c in p.get("cast") or [] if (c.get("name") or "").strip()]}
                      for p in sorted(self.P.values(), key=lambda p: -(p.get("created") or 0))]
        return {"cards": cards, "movies": movies, "most": MOST_IN_A_MOVIE}

    # ------------------------------------------------------------------ stars
    def stars(self):
        try:
            return set(json.loads(self.file.read_text()).get("starred") or [])
        except (OSError, ValueError, AttributeError):
            return set()

    def star(self, cid, on):
        if not isinstance(cid, str) or not cid:
            raise ValueError("Which character?")
        with self.stars_lock:
            stars = self.stars()
            (stars.add if on else stars.discard)(cid)
            tmp = self.file.with_name(self.file.name + ".tmp")
            tmp.write_text(json.dumps({"starred": sorted(stars)}, indent=1))
            os.replace(tmp, self.file)
        return {"ok": True}

    # ------------------------------------------------------------------ adding to a movie
    def add(self, pid, cid, replace=False):
        """Put the gallery character `cid` into movie `pid`: a new character, or, with `replace`, the movie's own
        character of the same name gets this description and picture (its earlier pictures stay as versions)."""
        card = next((c for c in self.cards() if c["id"] == cid), None)
        if card is None:
            raise ValueError("That character is no longer in the gallery (its movie or picture was removed).")
        src_pid, src_cid = card["from"]
        with self.lock:
            p = self.P.get(pid)
            if p is None:
                raise ValueError("That movie no longer exists.")
            src_p = self.P.get(src_pid)
            src = next((c for c in (src_p or {}).get("cast") or [] if c.get("id") == src_cid), None)
            if src is None or not src.get("ref"):
                raise ValueError("That character was just changed in its movie. Reload the page and try again.")
            picture = self.media_dir(src_pid) / src["ref"]
            if not picture.is_file():
                raise ValueError("That character's picture file is missing.")
            name, look, voice, pitch = card["name"], card["look"], card["voice"], card["pitch"]
            cast = p.setdefault("cast", [])
            same = next((c for c in cast if (c.get("name") or "").strip().lower() == name.lower()), None)
            if same is not None:
                if pid == src_pid and same.get("id") == src_cid:
                    raise ValueError(f"{name} is already in this movie.")
                mine = self.media_dir(pid) / same["ref"] if same.get("ref") else None
                same_picture = bool(mine and mine.is_file() and self.fingerprint(mine) == self.fingerprint(picture))
                if (same.get("look") or "").strip() == look and same_picture \
                        and (not voice or self.voice_of(same) == (voice, pitch)):
                    raise ValueError(f"{name} is already in this movie, looking and sounding just like this.")
                if not replace:
                    raise ValueError(f"This movie already has a character named {name}.")
                target = same
                target["look"] = look
            else:
                if len(cast) >= MOST_IN_A_MOVIE:
                    raise ValueError(f"This movie already has {MOST_IN_A_MOVIE} characters, the most it can have. "
                                     "Remove one first.")
                target = {"id": self.new_id("c"), "name": name, "look": look}
                cast.append(target)
            if same is None or not same_picture:
                # the picture counts as one chosen by hand: a script written again keeps it (app.merge_cast)
                self.set_ref(p, target, picture, own=True)
                target["ref_from"] = {"file": target["ref"], "movie": (src_p or {}).get("name") or "another movie"}
            if voice:   # their own voice comes with them (one without a voice leaves the movie's character's voice alone)
                target["voice"], target["pitch"] = voice, pitch
            self.save_project(p)
        return {"ok": True, "name": name, "movie": p.get("name") or "Untitled", "replaced": same is not None}

    def handle_post(self, path, b):
        if path == "/api/gallery/star":
            return self.star(b.get("id"), bool(b.get("on")))
        if path == "/api/gallery/add":
            return self.add(str(b.get("project") or ""), str(b.get("id") or ""), bool(b.get("replace")))
        raise ValueError("Unknown request")
