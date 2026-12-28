#!/usr/bin/env bash
# selftest.sh — prove an install end to end, in a throwaway folder. It touches nothing of yours:
# no real config, no real melody page, no real ~/.local/bin, and it never leaves this machine.
#
#   tests/selftest.sh            run everything
#   tests/selftest.sh --keep     keep the throwaway folder afterwards and print where it is
#
# What it proves: the installer links every command and writes the settings; a melody renders
# and publishes with no house address in the result; the right fact is announced (published,
# unchanged, revised); the hub accepts a subscription by invite only, delivers one signed
# POST per fact, refuses private targets, serves the page and byte ranges; a legacy ABC
# session is listed, converted for MuseScore and published; the live-control plugin is installed and a
# stand-in MuseScore receives commands; the listen/ tools hear the tempo, chords, grid and key of a
# rendered take; the MCP server lists and runs its tools.
set -uo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
KEEP=0; [ "${1:-}" = "--keep" ] && KEEP=1
listen_test_python=python3
if [ -n "${JAMAI_LISTEN_VENV:-}" ] && [ -x "$JAMAI_LISTEN_VENV/bin/python" ]; then
  listen_test_python="$JAMAI_LISTEN_VENV/bin/python"
fi
T="$(mktemp -d "${TMPDIR:-/tmp}/jamai-selftest.XXXXXX")"
PIDS=()
cleanup() {
  for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null; done
  if [ "$KEEP" -eq 1 ]; then echo "kept: $T"; else rm -rf "$T"; fi
}
trap cleanup EXIT

# Nothing of the caller's settings may leak into the test.
for v in $(env | sed -n 's/^\(JAMAI_[A-Z0-9_]*\|GMUSIC_[A-Z0-9_]*\)=.*/\1/p'); do unset "$v"; done
export JAMAI_CONFIG_DIR="$T/config"
# MuseScore keeps its logs and settings under these: give it the throwaway folder too.
export XDG_DATA_HOME="$T/xdg/data" XDG_CONFIG_HOME="$T/xdg/config" XDG_CACHE_HOME="$T/xdg/cache"
export JAMAI_MUSESCORE_PLUGINS_DIR="$T/msplugins"
export JAMAI_MUSESCORE_LIVE_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')"
export JAMAI_BIN="$T/bin"
export PATH="$T/bin:$PATH"

pass=0; fail=0
ok()   { pass=$((pass + 1)); printf 'ok    %s\n' "$1"; }
bad()  { fail=$((fail + 1)); printf 'FAIL  %s\n' "$1"; [ -n "${2:-}" ] && printf '      %s\n' "$2"; }
skipped=0
skip() { skipped=$((skipped + 1)); printf 'skip  %s\n' "$1"; }
check(){ local what="$1"; shift; if "$@" >/dev/null 2>&1; then ok "$what"; else bad "$what" "command: $*"; fi; }
free_port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()'; }
wait_for() { local i; for i in $(seq 1 "${2:-50}"); do eval "$1" >/dev/null 2>&1 && return 0; sleep 0.2; done; return 1; }

echo "── install"
JAMAI_STATE_DIR="$T/state" JAMAI_MELODY_DIR="$T/site/melody" JAMAI_PUBLIC_BASE="https://music.example.org/melody" \
JAMAI_SITE_TITLE="Selftest Atelier" JAMAI_SITE_BYLINE="A test person" JAMAI_HUB_PUBLIC_URL="https://music.example.org/hub" \
  "$ROOT/install.sh" --yes > "$T/install.log" 2>&1
check "installer exits 0" test "$?" -eq 0
n_tools="$(sed -n '/^TOOLS=(/,/)$/p' "$ROOT/install.sh" | grep -o -E '[a-z]+/[A-Za-z0-9._-]+' | wc -l)"
check "every command is linked ($n_tools)" test "$(find "$T/bin" -maxdepth 1 -type l | wc -l)" -eq "$n_tools"
check "install.sh --check finds no drift" "$ROOT/install.sh" --check
check "jamai.env holds the melody folder" grep -q "^JAMAI_MELODY_DIR=$T/site/melody$" "$T/config/jamai.env"
check "jamai.env holds this checkout" grep -q "^JAMAI_CORE_ROOT=$ROOT$" "$T/config/jamai.env"
check "an admin token was generated" grep -q '^JAMAI_HUB_ADMIN_TOKEN=.\{20,\}' "$T/config/secrets.env"
check "secrets.env is mode 600" test "$(stat -c %a "$T/config/secrets.env")" = 600
check "the token is not in jamai.env" bash -c "! grep -q TOKEN '$T/config/jamai.env'"
# From here on the settings come from the files, as they would for a person.
jamai config set JAMAI_STATE_DIR "$T/state" >/dev/null
check "config get reads the file" test "$(jamai config get JAMAI_PUBLIC_BASE)" = "https://music.example.org/melody"
check "config show hides the secret" bash -c "jamai config show | grep JAMAI_HUB_ADMIN_TOKEN | grep -q hidden"
check "config get hides the secret" test "$(jamai config get JAMAI_HUB_ADMIN_TOKEN 2>/dev/null)" = "(set, hidden)"
check "config get --reveal prints the secret" bash -c "test \"\$(jamai config get JAMAI_HUB_ADMIN_TOKEN --reveal)\" = \"\$(sed -n 's/^JAMAI_HUB_ADMIN_TOKEN=//p' '$T/config/secrets.env')\""
check "the environment wins over the file" test "$(JAMAI_HUB_PORT=1234 jamai config get JAMAI_HUB_PORT)" = 1234
check "an undeclared name is refused" bash -c "! jamai config set NOT_DECLARED x"
jamai doctor > "$T/doctor.log" 2>&1; doctor_rc=$?
check "doctor reports the render chain" grep -q '^Render chain:' "$T/doctor.log"
if [ "$doctor_rc" -ne 0 ]; then
  echo; cat "$T/doctor.log"; echo
  echo "The render chain is incomplete on this machine, so the rest cannot run. $pass passed, $fail failed so far."
  exit 1
fi

echo "── render"
jamai-render "$ROOT/examples/first-light.abc" > "$T/render.log" 2>&1
check "jamai-render exits 0" test "$?" -eq 0
check "it wrote an MP3" test -s "$T/state/renders/first-light/first-light.mp3"
check "it wrote a MIDI file" test -s "$T/state/renders/first-light/first-light.mid"
check "it published nothing" test ! -e "$T/site/melody/melodies.json"

echo "── publish"
jamai-publish-melody --note "a private session note" "$ROOT/examples/first-light.abc" > "$T/publish1.log" 2>&1
check "first publication exits 0" test "$?" -eq 0
check "it prints the public address" grep -q 'https://music.example.org/melody/first-light.mp3' "$T/publish1.log"
check "the manifest has one melody" test "$(jq length "$T/site/melody/melodies.json")" -eq 1
check "the page carries the title" grep -q 'Selftest Atelier' "$T/site/melody/index.html"
check "the page links to the hub" grep -q 'https://music.example.org/hub/' "$T/site/melody/index.html"
check "one fact: melody.published" test "$(jq -r .type "$T/state/events/ledger.jsonl")" = melody.published
check "the fact leaves the note out" bash -c "! grep -q 'private session note' '$T/state/events/ledger.jsonl'"
check "the fact leaves the ABC out" bash -c "! grep -q 'K:D' '$T/state/events/ledger.jsonl'"
jamai-publish-melody "$ROOT/examples/first-light.abc" > "$T/publish2.log" 2>&1
check "same music again: no new fact" test "$(wc -l < "$T/state/events/ledger.jsonl")" -eq 1
check "and it says so" grep -q 'Not announced' "$T/publish2.log"
sed 's/D8 :|/D4 F4 :|/' "$ROOT/examples/first-light.abc" > "$T/revised.abc"
jamai-publish-melody --slug first-light "$T/revised.abc" > "$T/publish3.log" 2>&1
check "changed music: melody.revised" test "$(tail -n1 "$T/state/events/ledger.jsonl" | jq -r .type)" = melody.revised
check "the revision names what it revises" test -n "$(tail -n1 "$T/state/events/ledger.jsonl" | jq -r '.revises // empty')"
check "the manifest still has one melody" test "$(jq length "$T/site/melody/melodies.json")" -eq 1
check "no house address anywhere in the site" bash -c "! grep -rIl -E 'gmusicassembly|/home/gmusic|ferret-harmonic' '$T/site'"

echo "── hub"
HUB_PORT="$(free_port)"; RCV_PORT="$(free_port)"
JAMAI_HUB_ALLOW_PRIVATE_TARGETS=1 jamai-hub serve --port "$HUB_PORT" > "$T/hub.log" 2>&1 & PIDS+=($!)
python3 - "$RCV_PORT" "$T/received" > "$T/receiver.log" 2>&1 <<'EOF' &
import http.server, json, os, sys
port, out = int(sys.argv[1]), sys.argv[2]
os.makedirs(out, exist_ok=True)
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        n = len(os.listdir(out))
        with open(os.path.join(out, "%03d.json" % n), "wb") as fh:
            fh.write(json.dumps({"headers": dict(self.headers), "body": body.decode()}).encode())
        self.send_response(204); self.end_headers()
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
EOF
PIDS+=($!)
H="http://127.0.0.1:$HUB_PORT"
check "the hub answers" wait_for "curl -fsS $H/healthz"
check "the receiver answers" wait_for "curl -s -o /dev/null -X POST -d '{}' http://127.0.0.1:$RCV_PORT/warmup"
rm -f "$T/received"/*.json
check "the subscribe page is served" bash -c "curl -fsS $H/ | grep -q 'Receive each new melody'"
check "the melody page is served" bash -c "curl -fsS $H/melody/ | grep -q 'Selftest Atelier'"
check "a byte range answers 206" test "$(curl -s -o /dev/null -w '%{http_code}' -H 'Range: bytes=0-99' $H/melody/first-light.mp3)" = 206
check "a path outside the folder answers 404" test "$(curl -s -o /dev/null -w '%{http_code}' --path-as-is "$H/melody/../../config/secrets.env")" = 404
check "api/melodies leaves the ABC out" bash -c "curl -fsS $H/api/melodies | jq -e '.melodies[0] | has(\"abc\") | not'"
sub() { curl -s -X POST -H 'Content-Type: application/json' -d "$1" "$H/api/subscriptions"; }
check "no invite: refused" bash -c "curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{\"url\":\"http://127.0.0.1:$RCV_PORT/hook\"}' $H/api/subscriptions | grep -q 403"
INVITE="$(jamai-hub invite "selftest")"
check "an invite code is issued" test -n "$INVITE"
check "the invite file holds no usable code" bash -c "! grep -q '$INVITE' '$T/state/hub/invites.json'"
RESP="$(sub "{\"url\":\"http://127.0.0.1:$RCV_PORT/hook\",\"label\":\"selftest\",\"invite\":\"$INVITE\"}")"
SUB_ID="$(printf '%s' "$RESP" | jq -r '.id // empty')"; SUB_SECRET="$(printf '%s' "$RESP" | jq -r '.secret // empty')"
check "with the invite: subscribed" test -n "$SUB_ID" -a -n "$SUB_SECRET"
check "the subscription is anchored on the last fact, not on the clock" bash -c "curl -fsS -H 'Authorization: Bearer $SUB_SECRET' $H/api/subscriptions/$SUB_ID | jq -e --arg id \"\$(tail -n1 '$T/state/events/ledger.jsonl' | jq -r .id)\" '.subscription.after_fact == \$id'"
check "the same invite twice: refused" bash -c "curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d '{\"url\":\"http://127.0.0.1:$RCV_PORT/hook\",\"invite\":\"$INVITE\"}' $H/api/subscriptions | grep -q 403"
check "the wrong secret sees nothing" test "$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer nope' "$H/api/subscriptions/$SUB_ID")" = 404
check "the admin token lists subscriptions" bash -c "curl -fsS -H \"Authorization: Bearer \$(sed -n 's/^JAMAI_HUB_ADMIN_TOKEN=//p' '$T/config/secrets.env')\" $H/api/admin/subscriptions | jq -e '.subscriptions | length == 1'"
check "the admin list never shows a secret" bash -c "! curl -fsS -H \"Authorization: Bearer \$(sed -n 's/^JAMAI_HUB_ADMIN_TOKEN=//p' '$T/config/secrets.env')\" $H/api/admin/subscriptions | grep -q '$SUB_SECRET'"
sleep 4
check "facts older than the subscription are not sent" test "$(ls "$T/received" | wc -l)" -eq 0
printf 'X:1\nT:Second Light\nM:3/4\nL:1/8\nQ:1/4=96\nK:G\n|: G2 B2 d2 | c2 A2 F2 | G2 B2 d2 | g6 | e2 c2 A2 | d2 B2 G2 | A2 F2 D2 | G6 :|\n' > "$T/second.abc"
jamai-publish-melody "$T/second.abc" > "$T/publish4.log" 2>&1
check "a new melody is delivered" wait_for "test \$(ls '$T/received' | wc -l) -ge 1" 60
check "the signature verifies under the secret" python3 - "$T/received/000.json" "$SUB_SECRET" <<'EOF'
import hashlib, hmac, json, sys
got = json.load(open(sys.argv[1]))
headers = {k.lower(): v for k, v in got["headers"].items()}
want = "sha256=" + hmac.new(sys.argv[2].encode(), got["body"].encode(), hashlib.sha256).hexdigest()
fact = json.loads(got["body"])
assert headers["x-jamai-signature"] == want, "signature"
assert headers["x-jamai-event"] == "melody.published" and fact["slug"] == "second-light", "fact"
assert fact["url"] == "https://music.example.org/melody/second-light.mp3", "url"
EOF
sleep 4
check "the fact is delivered once" test "$(ls "$T/received" | wc -l)" -eq 1
check "the delivery is recorded" bash -c "jamai-hub deliveries 5 | grep -q '\"status\": \"delivered\"'"
check "a test delivery reaches the receiver" bash -c "curl -fsS -X POST -H 'Authorization: Bearer $SUB_SECRET' $H/api/subscriptions/$SUB_ID/ping | jq -e .delivered"
check "ending the subscription works" bash -c "curl -fsS -X DELETE -H 'Authorization: Bearer $SUB_SECRET' $H/api/subscriptions/$SUB_ID | jq -e .ended"

echo "── hub, as a public one (private targets refused)"
PUB_PORT="$(free_port)"
JAMAI_HUB_OPEN_SUBSCRIPTIONS=1 jamai-hub serve --port "$PUB_PORT" > "$T/hub-public.log" 2>&1 & PIDS+=($!)
P="http://127.0.0.1:$PUB_PORT"
check "the public hub answers" wait_for "curl -fsS $P/healthz"
code() { curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' -d "$1" "$P/api/subscriptions"; }
check "a loopback target is refused" test "$(code '{"url":"https://127.0.0.1/hook"}')" = 400
check "a private LAN target is refused" test "$(code '{"url":"https://192.168.1.10/hook"}')" = 400
check "a plain http target is refused" test "$(code '{"url":"http://93.184.216.34/hook"}')" = 400
check "an unknown event type is refused" test "$(code '{"url":"https://93.184.216.34/hook","events":["everything"]}')" = 400

echo "── hub, first subscriber on an empty ledger"
# A fresh install: someone subscribes before any melody exists. Their anchor is "".
EMPTY_PORT="$(free_port)"
JAMAI_STATE_DIR="$T/state-empty" JAMAI_MELODY_DIR="$T/site-empty/melody" \
JAMAI_HUB_ALLOW_PRIVATE_TARGETS=1 JAMAI_HUB_OPEN_SUBSCRIPTIONS=1 \
  jamai-hub serve --port "$EMPTY_PORT" > "$T/hub-empty.log" 2>&1 & PIDS+=($!)
E="http://127.0.0.1:$EMPTY_PORT"
check "the hub on an empty ledger answers" wait_for "curl -fsS $E/healthz"
EMPTY_ID="$(curl -s -X POST -H 'Content-Type: application/json' -d "{\"url\":\"http://127.0.0.1:$RCV_PORT/empty\"}" "$E/api/subscriptions" | jq -r '.id // empty')"
check "a subscription is accepted before any melody exists" test -n "$EMPTY_ID"
rm -f "$T/received"/*.json
JAMAI_STATE_DIR="$T/state-empty" JAMAI_MELODY_DIR="$T/site-empty/melody" \
  jamai-publish-melody "$ROOT/examples/first-light.abc" > "$T/publish-empty.log" 2>&1
check "the first melody reaches the first subscriber" wait_for "test \$(ls '$T/received' | wc -l) -ge 1" 60
# The anchor of a second subscription leaves the ledger (rotated): later melodies must still reach it.
curl -s -o /dev/null -X POST -H 'Content-Type: application/json' -d "{\"url\":\"http://127.0.0.1:$RCV_PORT/lost\"}" "$E/api/subscriptions"
: > "$T/state-empty/events/ledger.jsonl"
rm -f "$T/received"/*.json
JAMAI_STATE_DIR="$T/state-empty" JAMAI_MELODY_DIR="$T/site-empty/melody" \
  jamai-publish-melody "$T/second.abc" > "$T/publish-lost.log" 2>&1
# Both subscriptions receive it: the first one's anchor is "", the second one's was rotated away.
check "a subscription whose anchor left the ledger still receives what follows" wait_for "test \$(grep -l second-light '$T/received'/*.json | wc -l) -ge 2" 60

echo "── legacy sessions and MuseScore"
mkdir -p "$T/legacy/2025/notes" "$T/legacy/node_modules/x"
printf 'An older session. Free text sits above the tune, as in the real files.\n\n%% a comment\nX:1\nT:Old Session Theme\nC:an earlier agent\nM:6/8\nL:1/8\nQ:3/8=80\nK:Am\n|: A2 c e2 c | d2 B G2 B | A2 c e2 a | g3 e3 | f2 d B2 d | e2 c A2 c | B2 G E2 G | A6 :|\n' > "$T/legacy/2025/251017_old_session.abc"
printf 'not a tune\n' > "$T/legacy/2025/notes/empty.abc"
printf 'X:1\nT:Vendored\nK:C\nCDEF|\n' > "$T/legacy/node_modules/x/vendored.abc"
jamai-legacy list "$T/legacy" > "$T/legacy.out" 2>&1
check "jamai-legacy finds the session" grep -q 'Old Session Theme' "$T/legacy.out"
check "it reads the date from the file name" grep -q '^2025-10-17 ' "$T/legacy.out"
check "it leaves out vendored folders and files with no tune" grep -q '^1 session(s)$' "$T/legacy.out"
check "its JSON is valid" bash -c "jamai-legacy list --json '$T/legacy' | jq -e '.[0].key == \"Am\" and .[0].meter == \"6/8\"'"
jamai config set JAMAI_LEGACY_DIRS "$T/legacy" >/dev/null
check "JAMAI_LEGACY_DIRS is used when no folder is named" bash -c "jamai-legacy list | grep -q 'Old Session Theme'"
ms_bin=""; for c in musescore4 mscore4 mscore musescore musescore3 mscore3; do command -v "$c" >/dev/null 2>&1 && { ms_bin="$c"; break; }; done
if [ -n "$ms_bin" ]; then
  jamai-musescore --no-open --out "$T/ms" "$T/legacy/2025/251017_old_session.abc" > "$T/musescore.out" 2>&1
  check "jamai-musescore converts the session (with $ms_bin)" test "$?" -eq 0
  check "the MusicXML holds notes" grep -q '<note' "$T/ms/251017_old_session.musicxml"
  check "nothing was opened" grep -q 'opened.*no (--no-open)' "$T/musescore.out"
else
  skip "jamai-musescore: MuseScore is not installed on this machine (3 checks)"
  check "without MuseScore it says so and exits 3" bash -c "jamai-musescore --no-open '$T/legacy/2025/251017_old_session.abc' 2>&1 | grep -q 'MuseScore is not installed'; test \${PIPESTATUS[0]} -eq 3"
fi
if [ -n "$ms_bin" ]; then
  jamai-musescore --export pdf,mid,musicxml,mp3 --transpose-semitones 2 --out "$T/export" "$ROOT/examples/first-light.abc" > "$T/export.out" 2>&1
  check "--export writes pdf, mid, musicxml and mp3 through MuseScore" bash -c "for f in pdf mid musicxml mp3; do test -s '$T/export/first-light.'\$f || exit 1; done"
  check "--transpose-semitones 2 moves D major to E major" grep -q '<fifths>4</fifths>' "$T/export/first-light.musicxml"
  check "a format MuseScore cannot write is refused by name" bash -c "! jamai-musescore --export brf '$ROOT/examples/first-light.abc' 2>&1 | grep -q 'brf is not a format' && false || true; jamai-musescore --export brf '$ROOT/examples/first-light.abc' 2>&1 | grep -q 'brf is not a format'"
  check "--meta answers JSON with the measure count" bash -c "jamai-musescore --meta --out '$T/meta' '$ROOT/examples/first-light.abc' | jq -e '.metadata.measures == 16'"
else
  skip "--export and --meta: MuseScore is not installed on this machine (4 checks)"
fi
jamai-publish-melody "$T/legacy/2025/251017_old_session.abc" > "$T/publish-legacy.log" 2>&1
check "the legacy session publishes" grep -q 'https://music.example.org/melody/old-session-theme.mp3' "$T/publish-legacy.log"
check "and is announced as a new melody" test "$(tail -n1 "$T/state/events/ledger.jsonl" | jq -r '.type + " " + .slug')" = "melody.published old-session-theme"

echo "── fixed defects (gmusic1007/jamai-core#4)"
# A fake catt and a fake voice: these checks reach no speaker and no network.
export JAMAI_CAST_STATE="$T/cast-state"
mkdir -p "$T/fake"
ffmpeg -nostats -loglevel error -f lavfi -i anullsrc=r=44100:cl=mono -t 1 -q:a 9 "$T/fake/one-second.mp3"
printf '%s\n' '#!/usr/bin/env bash' \
  "echo \"\$*\" >> '$T/fake/catt.log'" \
  'case "$*" in' \
  "  scan) printf 'Scanning Chromecasts...\n10.0.0.2 - Bathroom speaker - Google Home Mini\n10.0.0.3 - Kitchen Tv - Google Cast Group\n10.0.0.4 - kitchen speaker - Google Home\n10.0.0.5 - bed - Google Cast Group\n10.0.0.6 - Bedroom speaker - Google Nest Mini\n10.0.0.7 - Television - Chromecast\n' ;;" \
  "  *status*) printf 'Time: 00:00:01 / 00:00:01 (100%%)\nState: PLAYING\n' ;;" \
  'esac' > "$T/fake/catt"
printf '%s\n' '#!/usr/bin/env bash' \
  "while [ \$# -gt 0 ]; do case \"\$1\" in --write-media) cp '$T/fake/one-second.mp3' \"\$2\"; shift 2 ;; *) shift ;; esac; done" > "$T/fake/edge-tts"
chmod +x "$T/fake/catt" "$T/fake/edge-tts"
say() { JAMAI_SAY_DEVICE= CATT="$T/fake/catt" EDGE_TTS="$T/fake/edge-tts" jamai-say "$@"; }
say -d Bathroom "hello" > "$T/say.out" 2>&1; say_rc=$?
check "jamai-say -d Bathroom finds \"Bathroom speaker\" and plays" bash -c "test $say_rc -eq 0 && grep -q 'Bathroom » → Bathroom speaker' '$T/say.out' && grep -q 'PREUVE' '$T/say.out'"
check "catt received the exact name" grep -q -- '^-d Bathroom speaker cast ' "$T/fake/catt.log"
check "the device names were cached in JAMAI_CAST_STATE" test -s "$T/cast-state/appareils.txt"
check "an exact name wins over a longer one (bed, not Bedroom speaker)" bash -c "export JAMAI_CAST_STATE='$T/cast-state' CATT='$T/fake/catt'; . '$ROOT/lib/jamai-devices.sh'; test \"\$(jamai_device_resolve bed)\" = bed"
say -d kitchen "hello" > "$T/say-kitchen.out" 2>&1; say_rc=$?
check "a name that fits two devices is refused, naming both (exit 2)" bash -c "test $say_rc -eq 2 && grep -q 'plusieurs appareils.*Kitchen Tv' '$T/say-kitchen.out' && grep -q 'kitchen speaker' '$T/say-kitchen.out'"
say -d garage "hello" > "$T/say-garage.out" 2>&1; say_rc=$?
check "an unknown name is refused with the names seen (exit 2)" bash -c "test $say_rc -eq 2 && grep -q 'Vus : .*Television' '$T/say-garage.out'"
JAMAI_SAY_DEVICE= jamai-say "hello" > /dev/null 2>&1; say_rc=$?
check "jamai-say without a device still refuses (exit 2)" test "$say_rc" -eq 2
JAMAI_CAST_DEVICE= CATT="$T/fake/catt" jamai-cast -d telev > "$T/cast.out" 2>&1; cast_rc=$?
check "jamai-cast -d telev finds Television, then asks for a page (exit 1)" bash -c "test $cast_rc -eq 1 && grep -q 'telev » → Television' '$T/cast.out'"
JAMAI_CAST_DEVICE= jamai-cast > /dev/null 2>&1; cast_rc=$?
check "jamai-cast without a device still refuses (exit 2)" test "$cast_rc" -eq 2
printf 'X:1\nT:Two Instruments\nM:4/4\nL:1/4\nQ:1/4=100\nK:C\nV:1\n%%%%MIDI program 24\nCDEF|G4|]\nV:2\n%%%%MIDI program 42\nC,4|C,4|]\n' > "$T/instruments.abc"
abc2midi "$T/instruments.abc" -o "$T/instruments.mid" > /dev/null 2>&1
jamai-midi.py "$T/instruments.mid" > "$T/instruments.txt" 2>&1
check "jamai-midi.py shows the nylon guitar (program 24)" grep -q 'programme 24 (Acoustic Guitar (nylon))' "$T/instruments.txt"
check "jamai-midi.py shows the cello (program 42)" grep -q 'programme 42 (Cello)' "$T/instruments.txt"
loudness() { ffmpeg -nostats -i "$1" -af volumedetect -f null - 2>&1 | sed -n 's/.*mean_volume: \(-\{0,1\}[0-9.]*\) dB.*/\1/p'; }
jamai-render --out "$T/gain0" --name g "$ROOT/examples/first-light.abc" > /dev/null 2>&1
jamai-render --out "$T/gain6" --name g --gain-db 6 "$ROOT/examples/first-light.abc" > /dev/null 2>&1
diff_db="$(awk -v a="$(loudness "$T/gain0/g.wav")" -v b="$(loudness "$T/gain6/g.wav")" 'BEGIN { printf "%.2f", b - a }')"
check "--gain-db 6 makes the render 6 dB louder (measured: $diff_db dB)" awk -v d="$diff_db" 'BEGIN { exit !(d > 5.5 && d < 6.5) }'
check "--gain-db refuses a word" bash -c "! jamai-render --gain-db loud '$ROOT/examples/first-light.abc' > /dev/null 2>&1"
jamai-publish-melody --gain-db 3 --no-announce "$ROOT/examples/first-light.abc" > /dev/null 2>&1
check "the manifest records the gain" test "$(jq -r '.[] | select(.slug == "first-light") | .gain_db' "$T/site/melody/melodies.json")" = 3
# jamai-say --help used to speak the word "--help". A speaker is named, and catt and edge-tts are
# /bin/false, so even a regression cannot reach a device.
check "jamai-say --help prints its usage and speaks nothing" bash -c "JAMAI_SAY_DEVICE=nowhere JAMAI_CAST_STATE='$T/cast' CATT=/bin/false EDGE_TTS=/bin/false jamai-say --help | grep -q '^Usage'"

echo "── live MuseScore (a stand-in on its own port, never the real one)"
python3 "$ROOT/tests/fake_musescore.py" "$JAMAI_MUSESCORE_LIVE_PORT" "$T/live.log" > "$T/fake-ms.log" 2>&1 & PIDS+=($!)
jamai-musescore --install-plugin > "$T/plugin.out" 2>&1
check "--install-plugin puts the plugin in MuseScore's plugins folder" cmp -s "$ROOT/musescore/musescore-mcp-websocket.qml" "$T/msplugins/musescore-mcp-websocket.qml"
check "a second run leaves it and says so" bash -c "jamai-musescore --install-plugin | grep -q 'already installed'"
check "the stand-in answers" wait_for "jamai-musescore --live ping"
check "--live ping gets pong" bash -c "jamai-musescore --live ping | jq -e '.result == \"pong\"'"
check "--live sends an action with its params" bash -c "jamai-musescore --live addNote '{\"pitch\":60,\"duration\":{\"numerator\":1,\"denominator\":4}}' >/dev/null && tail -n1 '$T/live.log' | jq -e '.action == \"addNote\" and .params.pitch == 60 and .params.duration.denominator == 4'"
quiet_port="$(free_port)"
check "with nothing listening, it says how to start the plugin (exit 3)" bash -c "JAMAI_MUSESCORE_LIVE_PORT=$quiet_port jamai-musescore --live ping 2>&1 | grep -q 'enable \"musescore-mcp-websocket\"'; test \${PIPESTATUS[0]} -eq 3"

echo "── installing MuseScore itself (offline: a stand-in file and a local release list)"
MS_ARCH="$(uname -m)"
if [ "$(uname -s)" = Linux ] && { [ "$MS_ARCH" = x86_64 ] || [ "$MS_ARCH" = aarch64 ]; }; then
  mkdir -p "$T/msrelease"
  FAKE_NAME="MuseScore-Studio-9.9.9.000000000-$MS_ARCH.AppImage"
  printf '#!/bin/sh\necho "MuseScore4 9.9.9"\n' > "$T/msrelease/$FAKE_NAME"
  FAKE_SHA="$(sha256sum "$T/msrelease/$FAKE_NAME" | cut -d' ' -f1)"
  printf '{"tag_name":"v9.9.9","assets":[{"name":"%s","size":40,"digest":"sha256:%s","browser_download_url":"file://%s"}]}' \
    "$FAKE_NAME" "$FAKE_SHA" "$T/msrelease/$FAKE_NAME" > "$T/msrelease/release.json"
  ms_env() { JAMAI_CONFIG_DIR="$T/config-ms" JAMAI_MUSESCORE_HOME="$T/mshome" JAMAI_MUSESCORE_RELEASE_JSON="$T/msrelease/$1" JAMAI_BIN="$T/msbin" "${@:2}"; }
  ms_env release.json jamai-musescore --install-musescore --dry-run > "$T/ms-dry.out" 2>&1
  check "--dry-run names the file and its checksum, and downloads nothing" bash -c "grep -q '$FAKE_SHA' '$T/ms-dry.out' && test ! -e '$T/mshome/$FAKE_NAME'"
  ms_env release.json jamai-musescore --install-musescore > "$T/ms-install.out" 2>&1
  check "--install-musescore installs the file when its checksum matches" test -x "$T/mshome/$FAKE_NAME"
  check "it sets JAMAI_MUSESCORE_BIN to that file" bash -c "grep -q -x 'JAMAI_MUSESCORE_BIN=$T/mshome/$FAKE_NAME' '$T/config-ms/jamai.env'"
  check "it puts the live-control plugin in place too" grep -q 'plugin' "$T/ms-install.out"
  check "a second run says it is already installed" bash -c "JAMAI_CONFIG_DIR='$T/config-ms' JAMAI_MUSESCORE_HOME='$T/mshome' JAMAI_MUSESCORE_RELEASE_JSON='$T/msrelease/release.json' JAMAI_BIN='$T/msbin' jamai-musescore --install-musescore | grep -q 'already installed'"
  sed "s/$FAKE_SHA/0000000000000000000000000000000000000000000000000000000000000000/" "$T/msrelease/release.json" > "$T/msrelease/bad.json"
  rm -f "$T/mshome/$FAKE_NAME"
  ms_env bad.json jamai-musescore --install-musescore > "$T/ms-bad.out" 2>&1; bad_rc=$?
  check "a file that does not match the checksum is refused and not installed" bash -c "test $bad_rc -eq 4 && grep -q 'does not match' '$T/ms-bad.out' && test ! -e '$T/mshome/$FAKE_NAME'"
else
  skip "--install-musescore: not a Linux x86_64 or aarch64 machine (6 checks)"
fi

echo "── listen"
# A rendered take with known chords, tempo and key: tests/listen-grid.abc, stereo like a real one.
jamai-render "$ROOT/tests/listen-grid.abc" > "$T/listen-render.log" 2>&1
LW="$T/state/renders/listen-grid/listen-grid.wav"
LJ="$ROOT/tests/listen_check.py"
check "the listen fixture renders, in stereo" test "$(ffprobe -v error -show_entries stream=channels -of csv=p=0 "$LW" 2>/dev/null)" = 2
jamai-measure.py "$LW" --temps "$T/beats.json" --json > "$T/measure.json" 2> "$T/measure.err"
check "jamai-measure reads a stereo WAV at its length and finds 120 BPM" python3 "$LJ" measure "$T/measure.json" "$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$LW")"
check "jamai-measure writes the beats for jamai-chords-audio" python3 "$LJ" beats "$T/beats.json"
check "jamai-measure marks the 32 s of music active and the rendered tail silent" python3 "$LJ" activity "$T/measure.json"
jamai-chords-audio.py "$LW" --temps "$T/beats.json" --par-temps --json > "$T/chords-audio.json" 2> "$T/chords-audio.err"
check "jamai-chords-audio hears 90 % of the chord roots through the voice" python3 "$LJ" roots "$T/chords-audio.json" 0.9
check "jamai-chords-audio writes the grid, 14 bars of 16 at least" python3 "$LJ" grid "$T/chords-audio.json" 14
check "jamai-chords-audio names E minor, by both methods" python3 "$LJ" key "$T/chords-audio.json"
jamai-chords-audio.py "$LW" --temps "$T/beats.json" --json-out "$T/chords-out.json" > "$T/chords-out.log" 2>&1
check "jamai-chords-audio writes a file with one chord per bar, its first grid in triads" python3 "$LJ" triads "$T/chords-out.json"
check "jamai-chords-audio reads a m4a through ffmpeg" bash -c "ffmpeg -nostdin -v error -y -i '$LW' -c:a aac '$T/take.m4a' && jamai-chords-audio.py '$T/take.m4a' | grep -q 'E minor'"
python3 "$LJ" make harm "$T/harm.mid" > /dev/null
jamai-grille.py "$T/harm.mid" --bpm 120 --abc "$T/harm.abc" > "$T/harm.out" 2>&1
check "jamai-grille writes ^D on each leading tone of E harmonic minor" python3 "$LJ" sign "$T/harm.abc" '^D' 2
abc2midi "$T/harm.abc" -o "$T/harm-back.mid" > /dev/null 2>&1
check "its ABC plays the notes it was given, and keeps the D natural a near key holds" python3 "$LJ" same "$T/harm.mid" "$T/harm-back.mid"
python3 "$LJ" make tie "$T/tie.mid" > /dev/null
jamai-grille.py "$T/tie.mid" --bpm 120 --abc "$T/tie.abc" > "$T/tie.out" 2>&1
abc2midi "$T/tie.abc" -o "$T/tie-back.mid" > /dev/null 2>&1
check "a major key tied with its relative minor is said to be decided by ear" grep -q 'relatif majeur ou mineur, à trancher' "$T/tie.out"
check "with two keys tied, jamai-grille moves no note and writes the A# ^A" bash -c "grep -q 'aucune note recalée' '$T/tie.out' && python3 '$LJ' sign '$T/tie.abc' '^A' 2 && python3 '$LJ' same '$T/tie.mid' '$T/tie-back.mid'"
python3 "$LJ" make collide "$T/collide.mid" > /dev/null
jamai-grille.py "$T/collide.mid" --bpm 120 --grille "4/4 · croche" --abc "$T/collide.abc" --brut > "$T/collide.out" 2>&1
abc2midi "$T/collide.abc" -o "$T/collide-back.mid" > /dev/null 2>&1
check "two attacks in one unit keep the louder and push nothing: 4 bars, 32 notes" bash -c "python3 '$LJ' bars '$T/collide.abc' 4 && python3 '$LJ' same '$T/harm.mid' '$T/collide-back.mid' && grep -q '32/64 attaques' '$T/collide.out'"
check "jamai-paroles marks a looping pass at the head of its result" python3 "$LJ" lyrics loop
check "jamai-paroles marks nothing on a clean pass" python3 "$LJ" lyrics clean
check "jamai-melodie merges a sung glide into its note and names an octave jump" python3 "$LJ" melody
check "listen-setup --dry-run names its three steps and installs nothing" bash -c "JAMAI_LISTEN_VENV='$T/listen-venv' jamai listen-setup --dry-run | grep -q 'nothing done' && test ! -e '$T/listen-venv'"
check "doctor reports the optional listening libraries" grep -q 'listen+' "$T/doctor.log"
if python3 -c 'import faster_whisper' 2>/dev/null; then
  skip "jamai-paroles without its libraries: this python3 has faster-whisper"
else
  JAMAI_LISTEN_VENV="$T/no-venv" jamai-paroles.py "$LW" > "$T/paroles.out" 2>&1; paroles_rc=$?
  check "jamai-paroles without its libraries says to run jamai listen-setup (exit 3)" bash -c "test $paroles_rc -eq 3 && grep -q 'jamai listen-setup' '$T/paroles.out'"
fi

echo "── Beat This! adapter (offline)"
BJ="$ROOT/tests/beat_this_check.py"
check "Beat This! CLI emits the click grid within 70 ms with a stub checkpoint" python3 "$BJ" beats "$T"
check "chords-audio reads Beat This! --temps without changes" bash -c "jamai-chords-audio.py '$LW' --temps '$T/click-beats.json' --json-out '$T/beat-chords.json' >/dev/null && jq -e '.tempo_bpm == 120' '$T/beat-chords.json'"
check "grille reads Beat This! --temps without changes" bash -c "jamai-grille.py '$T/harm.mid' --temps '$T/click-beats.json' --json-out '$T/beat-grille.json' >/dev/null && jq -e '.pouls_retenu == 0.5' '$T/beat-grille.json'"
JAMAI_LISTEN_VENV="$T/no-venv" python3 -S "$ROOT/listen/jamai-beats.py" "$T/click.wav" > "$T/no-beats.out" 2>&1
beat_rc=$?
check "Beat This! without its libraries names jamai listen-setup (exit 3)" bash -c "test $beat_rc -eq 3 && grep -q 'jamai listen-setup' '$T/no-beats.out'"
if "$listen_test_python" -c 'import pretty_midi, mido' >/dev/null 2>&1; then
  check "quantize writes local bar tempos, key, meter, pickup and guarded notes" "$listen_test_python" "$BJ" quantize "$T"
else
  skip "quantize MIDI round trip needs the optional listen venv"
fi

echo "── composition folders (the Compositions page and the Studio read composition.json)"
JC=jamai-composition
mkdir -p "$T/compositions"
$JC new "$T/compositions/berceuse-test" --title "Berceuse test" --key Am --bpm 57 > /dev/null
check "jamai-composition new writes the fields both readers read" jq -e '.title == "Berceuse test" and .slug == "berceuse-test" and .key == "Am" and .bpm == 57 and (.created | test("Z$")) and .updated == .created and .clips == [] and .chords == [] and .sections == []' "$T/compositions/berceuse-test/composition.json"
check "a new composition passes the check" $JC check "$T/compositions/berceuse-test"
check "new refuses a folder that already has one (exit 3)" bash -c "$JC new '$T/compositions/berceuse-test' --title X 2>/dev/null; test \$? -eq 3"
check "new refuses a folder name the Studio cannot show (exit 2)" bash -c "$JC new '$T/compositions/Berceuse test' --title X 2>/dev/null; test \$? -eq 2"
mkdir -p "$T/compositions/berceuse-test/variations"
printf 'not really audio\n' > "$T/compositions/berceuse-test/finale.mp3"
printf 'not really audio\n' > "$T/compositions/berceuse-test/variations/v2.mp3"
printf 'not really an image\n' > "$T/compositions/berceuse-test/score.png"
$JC add "$T/compositions/berceuse-test" finale.mp3 --label "Version finale" > /dev/null
$JC add "$T/compositions/berceuse-test" score.png --label "Partition" > /dev/null
$JC add "$T/compositions/berceuse-test" variations/v2.mp3 --label "Variation 2" > "$T/compositions/add-sub.log"
check "add puts a clip and a picture as {filename, label, addedAt}" jq -e '[.clips[].filename] == ["finale.mp3", "variations/v2.mp3"] and .images[0].filename == "score.png" and .clips[0].label == "Version finale" and (.clips[0].addedAt | test("Z$"))' "$T/compositions/berceuse-test/composition.json"
check "add warns about 404s in older Compositions pages" grep -q '^warn	variations/v2.mp3 is in a subfolder' "$T/compositions/add-sub.log"
check "a clip in a subfolder is a warning, not an error" bash -c "$JC check '$T/compositions/berceuse-test' | grep -q '^warn.*clips\[1\]' && $JC check '$T/compositions/berceuse-test' > /dev/null"
mkdir -p "$T/compositions/berceuse-pour-jericho"
cp "$ROOT/tests/berceuse-composition-261209.json" "$T/compositions/berceuse-pour-jericho/composition.json"
$JC check "$T/compositions/berceuse-pour-jericho" > "$T/compositions/berceuse.check"; berceuse_rc=$?
check "the Berceuse's own schema (titre, tonalite, clips as text) fails the check (exit 1)" test "$berceuse_rc" -eq 1
check "it says the page would show undefined, and that titre is the title" grep -q 'title — missing: the Compositions page shows "undefined" (it has .Berceuse pour Jericho.: write it as title)' "$T/compositions/berceuse.check"
check "it says Invalid Date for created and updated" test "$(grep -c 'Invalid Date' "$T/compositions/berceuse.check")" -eq 2
check "it says each of the 7 clips written as text stops the composition's page" test "$(grep -c 'is not an object {filename, label, addedAt}: the composition.s page stops on it (HTTP 500)' "$T/compositions/berceuse.check")" -eq 7
check "it points accords and tonalite to chords and key" bash -c "grep -q 'it has accords: write them as chords' '$T/compositions/berceuse.check' && grep -q 'it has tonalite: write the key as key' '$T/compositions/berceuse.check'"
mkdir -p "$T/compositions/william-op001"
printf '{"title":"Op 1","slug":"op001-other","created":"2026-08-17T08:01:00Z","updated":"2026-08-17T08:01:00Z","key":"C","clips":[],"sections":[{"name":"A","chords":["Bb","Dm"]},{"name":"B","chords":"F,Bb"}]}\n' > "$T/compositions/william-op001/composition.json"
$JC check "$T/compositions/william-op001" > "$T/compositions/william.check"
check "a slug that is not the folder's name is an error: the card links to a page that does not exist" grep -q "^error.*slug — 'op001-other' is not the folder's name 'william-op001'" "$T/compositions/william.check"
check "section chords are taken as text or as a list, as both readers take them" bash -c "! grep -q 'sections' '$T/compositions/william.check'"
$JC check --all "$T/compositions" > "$T/compositions/all.check"
check "check --all reads every folder that holds a composition.json" test "$(cut -f2 "$T/compositions/all.check" | sort -u | wc -l)" -eq 3

echo "── electro-house"
jamai stems --style electro-house --arrangement "$ROOT/examples/electro-house.json" --out "$T/house" > "$T/house.log" 2>&1
check "electro-house renders WAV, MP3 and seven stems" bash -c 'test -s "$1/beat.wav" && test -s "$1/beat.mp3" && test "$(find "$1/stems" -name "*.wav" | wc -l)" -eq 7' _ "$T/house"
check "electro-house will not overwrite a render" bash -c '! jamai-stems --style electro-house --arrangement "$1" --out "$2" >/dev/null 2>&1' _ "$ROOT/examples/electro-house.json" "$T/house"

echo "── mcp"
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"selftest","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"jamai_list_melodies","arguments":{}}}' \
  '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"jamai_chords","arguments":{"midi_path":"'"$T/site/melody/second-light.mid"'","beats_per_bar":3}}}' \
  '{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"no_such_tool","arguments":{}}}' \
  '{"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"jamai_legacy_list","arguments":{}}}' \
  '{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"musescore_live_status","arguments":{}}}' \
  '{"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"musescore_live","arguments":{"action":"setTempo","params":{"bpm":72}}}}' \
  '{"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"musescore_live","arguments":{"action":"rm"}}}' \
  '{"jsonrpc":"2.0","id":10,"method":"tools/call","params":{"name":"musescore_live","arguments":{"action":"addDynamic","params":{"dynamic":"f"}}}}' \
  '{"jsonrpc":"2.0","id":11,"method":"tools/call","params":{"name":"jamai_measure","arguments":{"path":"'"$LW"'"}}}' \
  '{"jsonrpc":"2.0","id":12,"method":"tools/call","params":{"name":"jamai_chords_audio","arguments":{"path":"'"$LW"'","beats_path":"'"$T/beats.json"'"}}}' \
  '{"jsonrpc":"2.0","id":13,"method":"tools/call","params":{"name":"jamai_grid","arguments":{"path":"'"$T/harm.mid"'","bpm":120,"abc_out":"'"$T/mcp-harm.abc"'","author":"A test person"}}}' \
  '{"jsonrpc":"2.0","id":14,"method":"tools/call","params":{"name":"jamai_composition","arguments":{"folders":["'"$T/compositions/berceuse-pour-jericho"'"]}}}' \
  | jamai-mcp > "$T/mcp.out" 2> "$T/mcp.err"
check "mcp answers initialize" bash -c "sed -n 1p '$T/mcp.out' | jq -e '.result.serverInfo.name == \"jamai-core\"'"
check "mcp lists 25 tools including jamai_beats and jamai_stems" jq -se '.[1].result.tools | length == 25 and any(.[]; .name == "jamai_stems") and any(.[]; .name == "jamai_beats")' "$T/mcp.out"
check "mcp lists the melodies" bash -c "sed -n 3p '$T/mcp.out' | jq -e '.result.isError == false and (.result.content[0].text | test(\"second-light\"))'"
check "mcp names chords from a MIDI file" bash -c "sed -n 4p '$T/mcp.out' | jq -e '.result.isError == false'"
check "mcp refuses an unknown tool" bash -c "sed -n 5p '$T/mcp.out' | jq -e '.error.code == -32601'"
check "mcp lists the legacy sessions" bash -c "sed -n 6p '$T/mcp.out' | jq -e '.result.isError == false and (.result.content[0].text | test(\"Old Session Theme\"))'"
check "mcp finds MuseScore listening" bash -c "sed -n 7p '$T/mcp.out' | jq -e '.result.isError == false and (.result.content[0].text | test(\"MuseScore is listening\"))'"
check "mcp changes the tempo in the open score" bash -c "sed -n 8p '$T/mcp.out' | jq -e '.result.isError == false' >/dev/null && jq -s -e 'map(select(.action == \"setTempo\" and .params.bpm == 72)) | length == 1' '$T/live.log'"
check "mcp refuses an action MuseScore does not know" bash -c "sed -n 9p '$T/mcp.out' | jq -e '.result.isError == true'"
check "mcp sends a forte to the open score" bash -c "sed -n 10p '$T/mcp.out' | jq -e '.result.isError == false' >/dev/null && tail -n1 '$T/live.log' | jq -e '.action == \"addDynamic\" and .params.dynamic == \"f\"'"
check "the plugin answers every action the agent tool offers" bash -c "for a in \$(python3 -c \"import re; s=open('$ROOT/mcp/jamai-mcp').read(); print(' '.join(re.findall(r'\\\"([a-zA-Z]+)\\\"', s[s.index('LIVE_ACTIONS = ['):s.index(']', s.index('LIVE_ACTIONS = ['))])))\"); do grep -q \"case \\\"\$a\\\":\" '$ROOT/musescore/musescore-mcp-websocket.qml' || { echo missing \$a; exit 1; }; done"
check "mcp measures a recording" bash -c "sed -n 11p '$T/mcp.out' | jq -e '.result.isError == false and (.result.content[0].text | test(\"120.0 BPM\"))'"
check "mcp names the chords and key of a recording" bash -c "sed -n 12p '$T/mcp.out' | jq -e '.result.isError == false and (.result.content[0].text | test(\"E minor\"))'"
check "mcp tells an agent to listen with its tools before writing a script" bash -c "sed -n 1p '$T/mcp.out' | jq -e '.result.instructions | test(\"jamai_measure\")'"
check "mcp grid advice names jamai_render, and the score carries the author given" bash -c "sed -n 13p '$T/mcp.out' | jq -e '.result.content[0].text | test(\"jamai_render\") and (test(\"abcm2ps\") | not)' && grep -q '^C:A test person' '$T/mcp-harm.abc'"
check "mcp checks a composition folder and says what the page would show" bash -c "jq -s -e 'map(select(.id == 14)) | .[0].result | .isError == true and (.content[0].text | test(\"undefined\"))' '$T/mcp.out'"
check "a notification gets no answer" test "$(wc -l < "$T/mcp.out")" -eq 14

echo "── suno"
check "jamai-suno answers --help through its link" bash -c "jamai-suno --help | grep -q 'prepare,generate,tools,login,status'"
check "jamai-suno passes its tests against a local Suno mock" python3 "$ROOT/tests/test_suno.py"

echo "── package"
check "no house value in the packaged code" bash -c "! grep -rIn -E '/home/gmusic|gmusicassembly\.com|ferret-harmonic|tail3b11eb|192\.168\.[0-9]+\.[0-9]+' '$ROOT/bin' '$ROOT/lib' '$ROOT/publish' '$ROOT/render' '$ROOT/mcp' '$ROOT/listen' '$ROOT/workshop' '$ROOT/broadcast' '$ROOT/moments' '$ROOT/suno' '$ROOT/install.sh' '$ROOT/settings' '$ROOT/claude'"
check "plugin manifests are valid JSON" bash -c "jq -e . '$ROOT/.claude-plugin/marketplace.json' '$ROOT/claude/jamai/.claude-plugin/plugin.json' '$ROOT/claude/jamai/.mcp.json'"
"$ROOT/install.sh" --uninstall > "$T/uninstall.log" 2>&1
check "uninstall removes every link" test "$(find "$T/bin" -maxdepth 1 -type l | wc -l)" -eq 0
check "uninstall keeps the config" test -s "$T/config/jamai.env"

echo
echo "$pass passed, $fail failed, $skipped skipped"
[ "$fail" -eq 0 ] && echo "Whole. Install with: ./install.sh"
[ "$fail" -eq 0 ]
