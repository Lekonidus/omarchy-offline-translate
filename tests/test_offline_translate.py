"""Tests for bin/offline-translate. Run with the plugin venv: tests/run_all.sh

Server tests use OMARCHY_TRANSLATE_FAKE=1 (no model) in a private runtime and
config dir. Detection and real-model tests need `offline-translate setup`.
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "bin" / "offline-translate"
loader = importlib.machinery.SourceFileLoader("offline_translate", str(HELPER))
spec = importlib.util.spec_from_loader("offline_translate", loader)
ot = importlib.util.module_from_spec(spec)
loader.exec_module(ot)

HAVE_LID = ot.LID_FILE.is_file()
HAVE_MODEL = ot.is_installed(ot.load_config())


class Isolated(unittest.TestCase):
    """Private XDG_RUNTIME_DIR / XDG_CONFIG_HOME; fake translator."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "run").mkdir(mode=0o700)
        self.env = {**os.environ, "XDG_RUNTIME_DIR": str(root / "run"), "XDG_CONFIG_HOME": str(root / "cfg"),
                    "OMARCHY_TRANSLATE_FAKE": "1"}
        self.rd = root / "run" / "omarchy-offline-translate"
        self.config({"idleSeconds": 5})

    def tearDown(self):
        self.helper("stop")
        self.tmp.cleanup()

    def config(self, cfg):
        path = Path(self.env["XDG_CONFIG_HOME"]) / "omarchy-offline-translate" / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg))

    def helper(self, *args, stdin="", env=None):
        return subprocess.run([sys.executable, str(HELPER), *args], input=stdin, capture_output=True, text=True,
                              env={**self.env, **(env or {})}, timeout=60)

    def run_translate(self, text, src="he"):
        out = self.helper("run", stdin=json.dumps({"text": text, "src": src}) + "\n").stdout
        return json.loads(out)

    def server_pid(self):
        return json.loads((self.rd / "state.json").read_text())["pid"]


class TextStructure(unittest.TestCase):
    def test_lines_and_blank_lines_survive(self):
        text = "The first line here. Second sentence.\n\nThird line"
        fake = ot.FakeTranslator(None)
        self.assertEqual(ot.translate_text(fake, text, "he"),
                         "[heb_Hebr] The first line here. [heb_Hebr] Second sentence.\n\n[heb_Hebr] Third line")

    def test_short_fragments_join_next_sentence(self):
        self.assertEqual(ot.split_text("Hi! How are you? I am fine today."),
                         [["Hi! How are you?", "I am fine today."]])

    def test_cjk_sentence_marks_split_without_spaces(self):
        self.assertEqual(ot.split_text("これはテストの文章です。明日また会いましょう。"),
                         [["これはテストの文章です。", "明日また会いましょう。"]])

    def test_long_line_without_punctuation_stays_one_chunk(self):
        line = "word " * 300
        self.assertEqual(ot.split_text(line), [[line.strip()]])

WORDNET = """<?xml version="1.0" encoding="UTF-8"?>
<LexicalResource><Lexicon id="oewn" language="en">
  <LexicalEntry id="oewn-mouse-n"><Lemma writtenForm="mouse" partOfSpeech="n"><Pronunciation>maʊs</Pronunciation></Lemma>
    <Form writtenForm="mice"/><Sense id="m1" synset="oewn-1-n"/></LexicalEntry>
  <LexicalEntry id="oewn-study-v"><Lemma writtenForm="study" partOfSpeech="v"/>
    <Sense id="s1" synset="oewn-2-v"/><Sense id="s2" synset="oewn-3-v"/></LexicalEntry>
  <LexicalEntry id="oewn-analyze-v"><Lemma writtenForm="analyze" partOfSpeech="v"/><Sense id="a1" synset="oewn-2-v"/></LexicalEntry>
  <LexicalEntry id="oewn-give_up-v"><Lemma writtenForm="give up" partOfSpeech="v"/><Sense id="g1" synset="oewn-4-v"/></LexicalEntry>
  <LexicalEntry id="oewn-brief-a"><Lemma writtenForm="brief" partOfSpeech="a"/><Sense id="b1" synset="oewn-5-a"/></LexicalEntry>
  <LexicalEntry id="oewn-brief-s"><Lemma writtenForm="brief" partOfSpeech="s"/><Sense id="b2" synset="oewn-6-s"/></LexicalEntry>
  <Synset id="oewn-1-n" members="oewn-mouse-n" partOfSpeech="n"><Definition>a small rodent &lt;b&gt;</Definition></Synset>
  <Synset id="oewn-2-v" members="oewn-study-v oewn-analyze-v" partOfSpeech="v"><Definition>consider in detail</Definition>
    <Example>study the situation</Example><Example>two</Example><Example>three</Example></Synset>
  <Synset id="oewn-3-v" members="oewn-study-v" partOfSpeech="v"><Definition>be a student</Definition></Synset>
  <Synset id="oewn-4-v" members="oewn-give_up-v" partOfSpeech="v"><Definition>stop trying</Definition></Synset>
  <Synset id="oewn-5-a" members="oewn-brief-a" partOfSpeech="a"><Definition>of short duration</Definition></Synset>
  <Synset id="oewn-6-s" members="oewn-brief-s" partOfSpeech="s"><Definition>concise</Definition></Synset>
</Lexicon></LexicalResource>
"""


def build_fixture_dictionary(data_dir):
    import gzip
    gz = Path(data_dir) / "wn.xml.gz"
    gz.parent.mkdir(parents=True, exist_ok=True)
    gz.write_bytes(gzip.compress(WORDNET.encode()))
    dest = Path(data_dir) / "omarchy-offline-translate" / "models" / "oewn-2025.sqlite"
    dest.parent.mkdir(parents=True, exist_ok=True)
    ot.build_dictionary(gz, dest)
    return dest


class Dictionary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real, ot.DICT_FILE = ot.DICT_FILE, build_fixture_dictionary(self.tmp.name)

    def tearDown(self):
        ot.DICT_FILE = self.real
        self.tmp.cleanup()

    def words(self, text):
        entries = ot.lookup(text)
        return entries and [(e["word"], e["pos"]) for e in entries]

    def test_lemmas_irregular_and_regular_forms(self):
        self.assertEqual(self.words("mouse"), [("mouse", "noun")])
        self.assertEqual(self.words("mice"), [("mouse", "noun")])
        self.assertEqual(self.words("studies"), [("study", "verb")])
        self.assertEqual(self.words("studied"), [("study", "verb")])
        self.assertEqual(self.words("  Give   up. "), [("give up", "verb")])
        self.assertEqual(self.words("Mouse’s"), None)

    def test_not_words(self):
        for text in ["getUser", "/usr/bin", "a b c d", "mouse mouse mouse mouse", "x" * 41, "1234", "שלום", ""]:
            with self.subTest(text=text):
                self.assertIsNone(ot.lookup(text))

    def test_satellite_adjectives_merge_and_synonyms_exclude_the_word(self):
        brief = ot.lookup("brief")
        self.assertEqual([len(e["senses"]) for e in brief], [2])
        study = ot.lookup("study")[0]["senses"][0]
        self.assertEqual(study["syn"], ["analyze"])
        self.assertEqual(study["ex"], ["study the situation", "two"], "two examples at most")

    def test_format(self):
        full = ot.format_entries(ot.lookup("study"))
        self.assertIn("study (verb)\n  1. consider in detail\n     \u201cstudy the situation\u201d", full)
        self.assertIn("Synonyms: analyze", full)
        self.assertEqual(ot.format_entries(ot.lookup("mice"), brief=True), "mouse (noun)  /maʊs/\n  1. a small rodent <b>")

    def test_upstream_notice_is_kept_in_the_database(self):
        import sqlite3
        source, text = sqlite3.connect(ot.DICT_FILE).execute("SELECT source, text FROM notice").fetchone()
        self.assertEqual(source, ot.DICT_URL)
        self.assertIn("THIS SOFTWARE AND DATABASE IS PROVIDED", text)

    def test_missing_dictionary_is_no_entry(self):
        ot.DICT_FILE = Path(self.tmp.name) / "missing.sqlite"
        self.assertIsNone(ot.lookup("mouse"))


@unittest.skipUnless(HAVE_LID, "run offline-translate setup first")
class Detection(unittest.TestCase):
    def popup(self, text):
        label, conf = ot.detect(text)
        return ot.should_popup(text, label, conf, 0.5)

    def test_non_english_pops_up(self):
        for text in ["שלום, מה שלומך היום?", "Привет, как дела?", "Bonjour tout le monde, comment ça va ?",
                     "今日はいい天気ですね", "مرحبا كيف حالك", "Das ist ein Test", "這是一個測試"]:
            with self.subTest(text=text):
                self.assertTrue(self.popup(text))

    def test_english_and_noise_do_not(self):
        for text in ["Hello world, this is a test.", "ok", "Merci", "hola", "https://example.com/a/b",
                     "/usr/share/omarchy", "def foo(x): return x+1", "1234 5678", "git commit -m 'fix'",
                     "npm install", "OK", "Thanks!"]:
            with self.subTest(text=text):
                self.assertFalse(self.popup(text))

    def test_every_language_maps_to_an_nllb_code(self):
        if not HAVE_MODEL:
            self.skipTest("model not installed")
        vocab = set(json.loads((ot.model_dir(ot.load_config()) / "shared_vocabulary.json").read_text()))
        self.assertEqual([k for k, (code, _) in ot.LANGS.items() if code not in vocab], [])


class Server(Isolated):
    def test_starts_on_demand_reuses_and_exits_when_idle(self):
        self.assertFalse((self.rd / "sock").exists())
        first = self.run_translate("שלום")
        self.assertEqual(first["text"], "[heb_Hebr] שלום")
        pid = self.server_pid()
        self.run_translate("עוד")
        self.assertEqual(self.server_pid(), pid, "second request must reuse the server")
        deadline = time.time() + 15
        while (self.rd / "state.json").exists() and time.time() < deadline:
            time.sleep(0.25)
        self.assertFalse((self.rd / "state.json").exists(), "server must exit after idleSeconds")
        self.assertFalse((self.rd / "sock").exists())
        time.sleep(0.3)
        self.assertFalse(Path(f"/proc/{pid}").exists(), "server process must be gone (RAM released)")

    def test_stop_unloads(self):
        self.run_translate("שלום")
        pid = self.server_pid()
        self.helper("stop")
        time.sleep(0.5)
        self.assertFalse(Path(f"/proc/{pid}").exists())

    def test_concurrent_first_requests_share_one_server(self):
        results, pids = [], set()

        def go(i):
            results.append(self.run_translate(f"טקסט {i}"))

        threads = [threading.Thread(target=go, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 6)
        self.assertTrue(all(r["ok"] for r in results), results)
        time.sleep(1)  # extra spawns notice the live server and leave
        live = subprocess.run(["pgrep", "-f", f"{HELPER} serve"], capture_output=True, text=True).stdout.split()
        mine = []
        for p in live:
            try:
                if self.env["XDG_RUNTIME_DIR"] in Path(f"/proc/{p}/environ").read_bytes().decode(errors="replace"):
                    mine.append(p)
            except OSError:
                pass
        self.assertEqual(mine, [str(self.server_pid())], "exactly one server stays")

    def test_request_after_idle_exit_restarts(self):
        self.config({"idleSeconds": 1})
        self.run_translate("שלום")
        time.sleep(7)  # idle floor is 5 s
        self.assertTrue(self.run_translate("שוב")["ok"])

    def test_bad_requests_get_errors_not_crashes(self):
        self.assertFalse(self.run_translate("")["ok"])
        self.assertFalse(self.run_translate("x" * (ot.MAX_TEXT + 1))["ok"])
        resp = self.run_translate("hello", src="xx")
        self.assertFalse(resp["ok"])
        self.assertIn("not supported", resp["error"])
        self.assertTrue(self.run_translate("שלום")["ok"], "server still serves after bad requests")

    def test_slow_model_load_does_not_time_out(self):
        resp = self.helper("run", stdin=json.dumps({"text": "שלום", "src": "he"}) + "\n",
                           env={"OMARCHY_TRANSLATE_FAKE_LOAD": "3"}).stdout
        self.assertTrue(json.loads(resp)["ok"])


class FakeNotifications(threading.Thread):
    """org.freedesktop.Notifications on a private bus: records Notify calls and
    answers bubbles that carry actions with `self.action` (None: never)."""

    def __init__(self, address):
        super().__init__(daemon=True)
        from jeepney.bus_messages import message_bus
        from jeepney.io.blocking import open_dbus_connection
        self.conn = open_dbus_connection(bus=address)
        self.conn.send_and_get_reply(message_bus.RequestName("org.freedesktop.Notifications"))
        self.calls, self.action, self.next_id, self.stop = [], None, 41, False

    def run(self):
        from jeepney import DBusAddress, HeaderFields, MessageType, new_method_return, new_signal
        sender = DBusAddress("/org/freedesktop/Notifications", interface="org.freedesktop.Notifications")
        while not self.stop:
            try:
                msg = self.conn.receive(timeout=0.2)
            except TimeoutError:
                continue
            except Exception:
                return
            if msg.header.message_type != MessageType.method_call:
                continue
            if msg.header.fields.get(HeaderFields.member) != "Notify":
                self.conn.send(new_method_return(msg))
                continue
            _, replaces, _, summary, body, actions, _, _ = msg.body
            nid = replaces or self.next_id
            self.next_id += 1
            self.calls.append({"id": nid, "replaces": replaces, "summary": summary, "body": body, "actions": actions})
            self.conn.send(new_method_return(msg, "u", (nid,)))
            if actions and self.action:
                time.sleep(0.2)
                self.conn.send(new_signal(sender, "ActionInvoked", "us", (nid, self.action)))


@unittest.skipUnless(HAVE_LID, "run offline-translate setup first")
class OnCopy(Isolated):
    """on-copy against a private D-Bus with a fake notification server, and
    fake wl-paste / wl-copy / omarchy-shell on PATH."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        fake = root / "fakebin"
        fake.mkdir()
        (fake / "wl-paste").write_text('#!/bin/bash\nprintf "%b\\n" "${FAKE_TYPES:-text/plain;charset=utf-8\\nUTF8_STRING}"\n')
        (fake / "wl-copy").write_text('#!/bin/bash\ncat > "$FAKE_COPIED"\n')
        (fake / "omarchy-shell").write_text('#!/bin/bash\nprintf "%s\\n" "$*" > "$FAKE_SUMMONED"\n')
        for f in fake.iterdir():
            f.chmod(0o755)
        self.copied, self.summoned = root / "copied", root / "summoned"
        self.bus = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"],
                                    stdout=subprocess.PIPE, text=True)
        address = self.bus.stdout.readline().strip()
        self.server = FakeNotifications(address)
        self.server.start()
        self.env.update(PATH=f"{fake}:{os.environ['PATH']}", FAKE_COPIED=str(self.copied),
                        FAKE_SUMMONED=str(self.summoned), DBUS_SESSION_BUS_ADDRESS=address,
                        OMARCHY_TRANSLATE_INITIAL_OK="1")

    def tearDown(self):
        self.server.stop = True
        self.bus.kill()  # popups still waiting on a click lose the bus and exit
        self.bus.wait()
        super().tearDown()

    def on_copy(self, text, env=None):
        self.helper("on-copy", stdin=text, env=env)
        return (self.rd / "last-copy").exists()

    def notifications(self, count, timeout=15):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if len(self.server.calls) >= count:
                return self.server.calls
            time.sleep(0.1)
        self.fail(f"expected {count} notifications, got {self.server.calls}")

    def wait_for(self, path, timeout=5):
        deadline = time.time() + timeout
        while not path.exists() and time.time() < deadline:
            time.sleep(0.1)
        return path.read_text()

    def test_popup_shows_translation_and_copy_works(self):
        self.server.action = "copy"
        self.assertTrue(self.on_copy("שלום, מה שלומך היום?"))
        placeholder, final = self.notifications(2)[:2]
        self.assertEqual(placeholder["summary"], "Hebrew → English")
        self.assertEqual(final["replaces"], placeholder["id"], "result replaces the placeholder bubble")
        self.assertEqual(final["body"], "[heb_Hebr] שלום, מה שלומך היום?")
        self.assertEqual(final["actions"], ["copy", "Copy English", "open", "Open in Translate"])
        self.assertEqual(self.wait_for(self.copied), "[heb_Hebr] שלום, מה שלומך היום?")

    def test_open_stashes_text_privately_and_summons_without_it(self):
        self.server.action = "open"
        self.on_copy("שלום, מה שלומך היום?")
        self.assertIn('{"stashed": true}', self.wait_for(self.summoned))
        self.assertNotIn("שלום", self.summoned.read_text())
        stash = self.rd / "open.json"
        self.assertEqual(stash.stat().st_mode & 0o777, 0o600)
        taken = json.loads(self.helper("take-open").stdout)
        self.assertEqual(taken, {"text": "שלום, מה שלומך היום?", "src": "he"})
        self.assertFalse(stash.exists(), "take-open removes the stash")
        self.assertEqual(json.loads(self.helper("take-open").stdout), {})

    def test_copied_text_never_appears_in_process_arguments(self):
        import random
        marker = "".join(random.choice("אבגדהוזחטיכלמנסעפצקרשת") for _ in range(16))
        self.on_copy(f"הסוד שלי הוא {marker} ואסור לספר לאף אחד")  # no action: popup keeps waiting
        self.notifications(2)
        leaks = []
        for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                if marker in cmdline.read_bytes().decode(errors="replace"):
                    leaks.append(cmdline.parent.name)
            except OSError:
                pass
        self.assertEqual(leaks, [])
        self.assertIn(marker, self.server.calls[1]["body"], "the text did reach the notification")

    def test_overlay_copy_goes_over_stdin(self):
        self.helper("copy", stdin=json.dumps({"text": "line one\nline two"}) + "\n")
        self.assertEqual(self.wait_for(self.copied), "line one\nline two")
        self.assertEqual(self.helper("copy", stdin="not json\n").returncode, 1)

    def test_markup_in_translation_is_escaped(self):
        self.on_copy("שלום <b>עולם</b> & חברים")
        self.assertIn("&lt;b&gt;", self.notifications(2)[1]["body"])

    def test_same_text_twice_pops_up_once(self):
        self.assertTrue(self.on_copy("שלום, מה שלומך היום?"))
        self.notifications(2)
        self.on_copy("שלום, מה שלומך היום?")
        time.sleep(1)
        self.assertEqual(len(self.server.calls), 2)

    def test_click_on_a_replaced_bubble_is_ignored_by_the_old_popup(self):
        self.on_copy("שלום, מה שלומך היום?")
        self.notifications(2)
        self.server.action = "copy"
        self.on_copy("Привет, как у тебя дела сегодня?")
        self.notifications(4)
        self.assertEqual(self.wait_for(self.copied), "[rus_Cyrl] Привет, как у тебя дела сегодня?")

    def test_initial_clipboard_when_watcher_starts_is_ignored(self):
        # The helper's parent here is a bash that just started, like a fresh wl-paste --watch.
        env = {**self.env}
        del env["OMARCHY_TRANSLATE_INITIAL_OK"]
        subprocess.run(["bash", "-c", f'"{sys.executable}" "{HELPER}" on-copy; true'], input="שלום, מה שלומך היום?",
                       text=True, env=env, timeout=30)
        self.assertFalse((self.rd / "last-copy").exists())

    def test_password_manager_hint_is_ignored(self):
        self.assertFalse(self.on_copy("סיסמה סודית מאוד", env={"FAKE_TYPES": "text/plain\\nx-kde-passwordManagerHint"}))

    def test_sensitive_clipboard_is_ignored(self):
        self.assertFalse(self.on_copy("סיסמה סודית מאוד", env={"CLIPBOARD_STATE": "sensitive"}))

    def test_popups_off_is_respected(self):
        self.config({"clipboardPopups": False})
        self.assertFalse(self.on_copy("שלום, מה שלומך היום?"))

    def test_english_is_ignored(self):
        self.assertFalse(self.on_copy("Just some English text here."))

    def test_huge_clipboard_is_ignored(self):
        self.assertFalse(self.on_copy("שלום " * 10000))

    def test_toggle_command(self):
        self.assertEqual(self.helper("popups", "off").stdout.strip(), "off")
        self.assertEqual(self.helper("popups", "toggle").stdout.strip(), "on")
        self.assertTrue(json.loads(self.helper("status").stdout)["config"]["clipboardPopups"])

    def use_fixture_dictionary(self):
        data = Path(self.tmp.name) / "data"
        build_fixture_dictionary(data)
        self.env["XDG_DATA_HOME"] = str(data)
        self.config({"idleSeconds": 5, "dictionaryPopups": True})

    def test_english_word_shows_definitions_and_copy_works(self):
        self.use_fixture_dictionary()
        self.server.action = "copy"
        self.assertTrue(self.on_copy("Mice"))
        (bubble,) = self.notifications(1)
        self.assertEqual(bubble["summary"], "Dictionary")
        self.assertEqual(bubble["body"], "mouse (noun)  /maʊs/\n  1. a small rodent &lt;b&gt;")
        self.assertEqual(bubble["actions"], ["copy", "Copy definition", "open", "Open in Translate"])
        self.assertEqual(self.wait_for(self.copied), "mouse (noun)  /maʊs/\n  1. a small rodent <b>")

    def test_dictionary_open_stashes_auto_source(self):
        self.use_fixture_dictionary()
        self.server.action = "open"
        self.on_copy("give up")
        self.wait_for(self.summoned)
        self.assertEqual(json.loads(self.helper("take-open").stdout), {"text": "give up", "src": "auto"})

    def test_dictionary_popups_are_off_by_default_and_toggle_on(self):
        self.use_fixture_dictionary()
        self.config({"idleSeconds": 5})
        self.assertFalse(self.on_copy("mice"))
        self.assertEqual(self.helper("dictionary", "on").stdout.strip(), "on")
        self.assertTrue(self.on_copy("mice"))
        self.assertEqual(self.helper("dictionary", "toggle").stdout.strip(), "off")

    def test_overlay_looks_up_words_without_the_server(self):
        self.use_fixture_dictionary()
        resp = self.run_translate("studies", src="auto")
        self.assertEqual((resp["note"], resp["text"].splitlines()[0]), ("Dictionary", "study (verb)"))
        self.assertFalse((self.rd / "sock").exists(), "no model server for a lookup")
        self.assertEqual(self.run_translate("study", src="fr")["text"], "[fra_Latn] study", "a forced language translates")

    def test_new_copy_ends_the_previous_popup(self):
        self.on_copy("שלום, מה שלומך היום?")  # no action: this popup keeps waiting
        self.notifications(2)
        first = int((self.rd / "popup.pid").read_text().split()[0])
        self.assertTrue(Path(f"/proc/{first}").exists())
        self.on_copy("Привет, как у тебя дела сегодня?")
        self.notifications(4)
        second = int((self.rd / "popup.pid").read_text().split()[0])
        time.sleep(0.5)
        self.assertNotEqual(first, second)
        self.assertFalse(Path(f"/proc/{first}").exists() and "Z" not in Path(f"/proc/{first}/stat").read_text().split()[2],
                         "the older popup process must be gone")
        self.assertTrue(Path(f"/proc/{second}").exists())

    def test_stale_popup_pid_is_not_killed(self):
        sleeper = subprocess.Popen(["sleep", "30"])
        try:
            self.rd.mkdir(mode=0o700, exist_ok=True)
            ot.private_file(self.rd / "popup.pid", f"{sleeper.pid} 1")  # pid alive, start time wrong
            self.on_copy("שלום, מה שלומך היום?")
            self.notifications(2)
            self.assertIsNone(sleeper.poll(), "a reused pid must survive")
        finally:
            sleeper.kill()


class Download(unittest.TestCase):
    """setup's downloads: exact size, digest and an overall deadline; failures leave nothing behind."""

    def setUp(self):
        import hashlib
        import http.server
        self.tmp = tempfile.TemporaryDirectory()
        self.body = os.urandom(300_000)
        self.sha = hashlib.sha256(self.body).hexdigest()
        body = self.body

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    if self.path == "/stall":  # never gets to the headers
                        time.sleep(5)
                    self.send_response(200)
                    self.end_headers()
                    if self.path == "/trickle":  # always making progress, never finishing
                        for i in range(50):
                            self.wfile.write(body[i:i + 1])
                            self.wfile.flush()
                            time.sleep(0.1)
                    self.wfile.write(body * (3 if self.path == "/big" else 1))
                except OSError:
                    pass  # the client hung up, as it should

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        self.dest = Path(self.tmp.name) / "file.bin"

    def tearDown(self):
        self.httpd.shutdown()
        self.tmp.cleanup()

    def test_exact_file_downloads(self):
        ot.download(self.url + "/ok", self.dest, len(self.body), sha256=self.sha)
        self.assertEqual(self.dest.read_bytes(), self.body)

    def test_oversized_response_is_cut_off_and_removed(self):
        with self.assertRaises(SystemExit) as e:
            ot.download(self.url + "/big", self.dest, len(self.body), sha256=self.sha)
        self.assertIn("more than the expected", str(e.exception))
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_overall_deadline_covers_headers_and_a_trickling_body(self):
        for path in ("/stall", "/trickle"):
            with self.subTest(path), self.assertRaises(SystemExit) as e:
                start = time.monotonic()
                ot.download(self.url + path, self.dest, len(self.body), sha256=self.sha, seconds=1)
            self.assertIn("took too long", str(e.exception))
            self.assertLess(time.monotonic() - start, 3)
            self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
        self.assertEqual(ot.signal.getitimer(ot.signal.ITIMER_REAL), (0.0, 0.0))


class FirstRunHint(Isolated):
    def test_hint_shows_once_on_a_fresh_install_and_never_after_setup(self):
        root = Path(self.tmp.name)
        fake = root / "fakebin"
        fake.mkdir()
        (fake / "notify-send").write_text('#!/bin/bash\necho "$*" >> "$FAKE_LOG"\n')
        (fake / "notify-send").chmod(0o755)
        log = root / "hints.log"
        env = {"PATH": f"{fake}:{os.environ['PATH']}", "FAKE_LOG": str(log),
               "XDG_DATA_HOME": str(root / "data"), "XDG_STATE_HOME": str(root / "state")}
        self.helper("first-run-hint", env=env)
        self.helper("first-run-hint", env=env)
        self.assertEqual(len(log.read_text().splitlines()), 1, "shown exactly once")
        self.assertIn("Set up now", log.read_text())
        if HAVE_MODEL:  # real data dir: already set up, so never shown
            log.unlink()
            self.helper("first-run-hint", env={**env, "XDG_DATA_HOME": str(ot.DATA_DIR.parent),
                                               "XDG_STATE_HOME": str(root / "state2")})
            self.assertFalse(log.exists())


@unittest.skipUnless(HAVE_MODEL, "model not installed")
class RealModel(unittest.TestCase):
    def test_hebrew_to_english(self):
        tr = ot.Translator(ot.model_dir(ot.load_config()))
        out = ot.translate_text(tr, "אני רוצה להזמין שולחן לשניים.\nתודה רבה!", "he").lower()
        self.assertIn("table", out)
        self.assertIn("\n", out)
        self.assertIn("thank", out)


if __name__ == "__main__":
    unittest.main()
