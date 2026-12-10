"""A stand-in for a RemGlk interpreter: speaks the GlkOte JSON protocol for a two-room game."""
import json
import sys

ROOMS = {"Hall": ("A long hall. A door leads north.", {"north": "Study"}),
         "Study": ("A quiet study. The hall is south.", {"south": "Hall"})}
room, moves, gen = "Hall", 0, 0


def send(text_lines, new_style=True, ask="line"):
    global gen
    gen += 1
    def runs(t):
        return [{"style": "normal", "text": t}] if new_style else ["normal", t]
    upd = {"type": "update", "gen": gen,
           "windows": [{"id": 1, "type": "buffer", "rock": 0}, {"id": 2, "type": "grid", "rock": 0}],
           "content": [{"id": 2, "lines": [{"line": 0, "content": runs(f"{room}   Score: 0   Moves: {moves}")}]},
                       {"id": 1, "text": [{"content": runs(t)} if t else {} for t in text_lines]}],
           "input": [{"id": 1, "gen": gen, "type": ask, "maxlen": 200}]}
    sys.stdout.write(json.dumps(upd, indent=1) + "\n\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    return json.loads(line) if line else None


assert read()["type"] == "init"
send(["", "Press any key."], ask="char")
assert read()["type"] == "char"
send(["FAKE GAME", "", room, ROOMS[room][0], ">"], new_style=False)
while True:
    ev = read()
    if ev is None:
        break
    cmd = ev["value"].strip().lower()
    moves += 1
    cmd = {"n": "north", "s": "south"}.get(cmd, cmd)
    if cmd in ROOMS[room][1]:
        room = ROOMS[room][1][cmd]
        send(["", room, ROOMS[room][0], ">"])
    elif cmd == "look":
        send(["", room, ROOMS[room][0], ">"])
    elif cmd == "die":
        send(["", "    *** You have died ***", "", "Would you like to RESTART, RESTORE or QUIT?", ">"])
    else:
        send(["You can't do that.", ">"])
