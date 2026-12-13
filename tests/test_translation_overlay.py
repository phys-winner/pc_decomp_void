"""Loose Properties/Sounds/Textures at the game root, with data/ still preferred."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ZIP = Path(r"D:/!!!to_upload/the void/RUS_for_the-void-2008-polish_md5_f3d846f2e5e7d3579f663489c62d190a.zip")
OUT = ROOT / "build/session-20261130/translation-overlay-test"
SDK = Path(os.environ.get("ANDROID_SDK", Path.home() / "AppData/Local/Android/Sdk")) / "platforms"
JAVA = Path(os.environ.get("JAVA_HOME", r"C:\Portable\jdk-24.0.1")) / "bin"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(cmd, **kwargs):
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        raise RuntimeError((result.stdout or "") + (result.stderr or ""))
    return result


def receipt():
    before = sha(ZIP.read_bytes())
    with zipfile.ZipFile(ZIP) as archive:
        files = [item for item in archive.infolist() if not item.is_dir()]
        roots = {}
        for item in files:
            top = item.filename.split("/")[0]
            roots[top] = roots.get(top, 0) + 1
        menu = archive.read("PROPERTIES/Strings/menu.txt")
        font = archive.read("Textures/Fonts/fontmain_16.ft")
        ogg = archive.getinfo("SOUNDS/agression_caterpillar#44.ogg")
        ogg_head = archive.open(ogg).read(4)
    text = menu.decode("utf-16")
    assert "Удалить сохранение" in text
    assert font[:4] != b"" and len(font) == 443372
    assert ogg_head == b"OggS" and ogg.file_size == 883629
    assert len(files) == 3670 and sum(item.file_size for item in files) == 1319318536
    assert roots == {"Textures": 515, "SOUNDS": 2997, "PROPERTIES": 158}
    after = sha(ZIP.read_bytes())
    assert before == after
    body = {
        "zip": str(ZIP),
        "sha256": before,
        "files": 3670,
        "uncompressed_bytes": 1319318536,
        "roots": roots,
        "menu": "PROPERTIES/Strings/menu.txt",
        "menu_sha256": sha(menu),
        "menu_text": "Удалить сохранение",
        "font": "Textures/Fonts/fontmain_16.ft",
        "font_bytes": len(font),
        "sound": "SOUNDS/agression_caterpillar#44.ogg",
        "sound_bytes": ogg.file_size,
        "sound_magic": "OggS",
    }
    dest = ROOT / "build/session-20261130/translation-zip-receipt.json"
    dest.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return menu


def compile_java(android_jar, classes, sources):
    classes.mkdir(parents=True, exist_ok=True)
    run([str(JAVA / "javac.exe"), "--release", "8", "-encoding", "UTF-8", "-cp", str(android_jar),
         "-d", str(classes), *map(str, sources)])


def java_tests(menu):
    stubs = OUT / "stubs"
    (stubs / "android/content").mkdir(parents=True, exist_ok=True)
    (stubs / "android/content/res").mkdir(parents=True, exist_ok=True)
    (stubs / "android/util").mkdir(parents=True, exist_ok=True)
    (stubs / "org/json").mkdir(parents=True, exist_ok=True)
    (stubs / "org/thevoid/port").mkdir(parents=True, exist_ok=True)
    (stubs / "org/json/JSONObject.java").write_text(
        "package org.json;\n"
        "import java.util.LinkedHashMap;\n"
        "import java.util.Map;\n"
        "public class JSONObject {\n"
        "  final Map<String, String> values;\n"
        "  public JSONObject(Map<String, String> values) { this.values = values; }\n"
        "  public String getString(String key) {\n"
        "    String value = values.get(key);\n"
        "    if (value == null) throw new JSONException(key);\n"
        "    return value;\n"
        "  }\n"
        "  public String optString(String key, String fallback) {\n"
        "    String value = values.get(key);\n"
        "    return value == null ? fallback : value;\n"
        "  }\n"
        "}\n", encoding="utf-8")
    (stubs / "org/json/JSONException.java").write_text(
        "package org.json;\npublic class JSONException extends RuntimeException {\n"
        "  public JSONException(String message) { super(message); }\n}\n", encoding="utf-8")
    (stubs / "org/json/JSONArray.java").write_text(
        "package org.json;\n"
        "import java.util.ArrayList;\n"
        "import java.util.LinkedHashMap;\n"
        "import java.util.List;\n"
        "import java.util.Map;\n"
        "public class JSONArray {\n"
        "  private final List<JSONObject> items = new ArrayList<JSONObject>();\n"
        "  public JSONArray(String text) {\n"
        "    int i = 0;\n"
        "    while (i < text.length() && text.charAt(i) != '[') ++i;\n"
        "    ++i;\n"
        "    while (i < text.length()) {\n"
        "      while (i < text.length() && Character.isWhitespace(text.charAt(i))) ++i;\n"
        "      if (i >= text.length() || text.charAt(i) == ']') break;\n"
        "      if (text.charAt(i) == ',') { ++i; continue; }\n"
        "      if (text.charAt(i) != '{') throw new JSONException(\"object\");\n"
        "      ++i;\n"
        "      Map<String, String> values = new LinkedHashMap<String, String>();\n"
        "      while (i < text.length()) {\n"
        "        while (i < text.length() && Character.isWhitespace(text.charAt(i))) ++i;\n"
        "        if (text.charAt(i) == '}') { ++i; break; }\n"
        "        if (text.charAt(i) == ',') { ++i; continue; }\n"
        "        String key = string(text, i);\n"
        "        i = end;\n"
        "        while (i < text.length() && text.charAt(i) != ':') ++i;\n"
        "        ++i;\n"
        "        while (i < text.length() && Character.isWhitespace(text.charAt(i))) ++i;\n"
        "        values.put(key, string(text, i));\n"
        "        i = end;\n"
        "      }\n"
        "      items.add(new JSONObject(values));\n"
        "    }\n"
        "  }\n"
        "  private int end;\n"
        "  private String string(String text, int at) {\n"
        "    if (text.charAt(at) != '\"') throw new JSONException(\"string\");\n"
        "    StringBuilder out = new StringBuilder();\n"
        "    for (int i = at + 1; i < text.length(); ++i) {\n"
        "      char c = text.charAt(i);\n"
        "      if (c == '\\\\') { out.append(text.charAt(++i)); continue; }\n"
        "      if (c == '\"') { end = i + 1; return out.toString(); }\n"
        "      out.append(c);\n"
        "    }\n"
        "    throw new JSONException(\"unterminated\");\n"
        "  }\n"
        "  public int length() { return items.size(); }\n"
        "  public JSONObject getJSONObject(int index) { return items.get(index); }\n"
        "}\n", encoding="utf-8")
    (stubs / "android/content/Context.java").write_text(
        "package android.content;\n"
        "public class Context {\n"
        "  private final android.content.res.AssetManager assets;\n"
        "  public Context(java.io.File root) { assets = new android.content.res.AssetManager(root); }\n"
        "  public android.content.res.AssetManager getAssets() { return assets; }\n"
        "}\n", encoding="utf-8")
    (stubs / "android/content/res/AssetManager.java").write_text(
        "package android.content.res;\n"
        "public class AssetManager {\n"
        "  private final java.io.File root;\n"
        "  public AssetManager(java.io.File root) { this.root = root; }\n"
        "  public java.io.InputStream open(String name) throws java.io.IOException {\n"
        "    return new java.io.FileInputStream(new java.io.File(root, name));\n"
        "  }\n"
        "}\n", encoding="utf-8")
    (stubs / "android/util/Log.java").write_text(
        "package android.util;\n"
        "public class Log {\n"
        "  public static int i(String tag, String message) { return 0; }\n"
        "  public static int w(String tag, String message) { System.err.println(tag + \": \" + message); return 0; }\n"
        "}\n", encoding="utf-8")
    settings = stubs / "org/thevoid/port/Settings.java"
    settings.write_text("package org.thevoid.port;\nfinal class Settings { static String portLanguage = \"\"; }\n",
                        encoding="utf-8")
    sources = [ROOT / "android/app/src/org/thevoid/port/ScriptOverrides.java",
               ROOT / "tests/TranslationOverlayTest.java", settings]
    behavior = [stubs / "android/content/Context.java", stubs / "android/content/res/AssetManager.java",
                stubs / "android/util/Log.java", stubs / "org/json/JSONObject.java",
                stubs / "org/json/JSONException.java", stubs / "org/json/JSONArray.java", *sources]
    run([str(JAVA / "javac.exe"), "--release", "8", "-encoding", "UTF-8", "-d", str(OUT / "behavior"),
         *map(str, behavior)])
    run([str(JAVA / "java.exe"), "-ea", "-cp", str(OUT / "behavior"),
         "org.thevoid.port.TranslationOverlayTest", str(OUT / "fixtures"), str(menu)])
    api_sources = [ROOT / "android/app/src/org/thevoid/port/ScriptOverrides.java", settings]
    compile_java(SDK / "android-26/android.jar", OUT / "api26", api_sources)
    compile_java(SDK / "android-37.2/android.jar", OUT / "api37", api_sources)


def parse_lookup(line):
    item = {}
    head, host_rest = line.split(" host=", 1)
    host, names = host_rest.split(" names=", 1)
    item["host"] = host.replace("\\", "/")
    item["names"] = [name for name in names.split("|") if name]
    for part in head.split()[1:]:
        key, value = part.split("=")
        item[key] = int(value)
    return item


def probe(exe, root, commands):
    script = "root " + str(root).replace("\\", "/") + "\n" + "\n".join(commands) + "\nquit\n"
    result = run([str(exe)], input=script)
    return [parse_lookup(line) for line in result.stdout.splitlines() if line.startswith("LOOKUP ")]


def bounded_realpath(compiler, env):
    helper = (ROOT / "android/host/translation_overlay.h").read_text()
    body = helper[helper.index("static void translation_slashes"):helper.index("static int translation_is_link")]
    fixture = r'''
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#undef _WIN32
static char *probe_realpath(const char *path, char *out) {
    assert(out == NULL);
    size_t n = strlen(path) + 1;
    char *result = malloc(n);
    assert(result);
    memcpy(result, path, n);
    return result;
}
#define realpath probe_realpath
'''
    fixture += body + r'''
int main(void) {
    struct { char path[8]; unsigned char guard[8]; } result;
    memset(&result, 0x5a, sizeof result);
    assert(translation_realpath("a\\b", result.path, sizeof result.path));
    assert(!strcmp(result.path, "a/b"));
    char long_path[4097];
    memset(long_path, 'a', sizeof long_path - 1);
    long_path[sizeof long_path - 1] = 0;
    assert(!translation_realpath(long_path, result.path, sizeof result.path));
    assert(!translation_realpath("x", result.path, 0));
    for (unsigned i = 0; i < sizeof result.guard; ++i) assert(result.guard[i] == 0x5a);
    return 0;
}
'''
    source, exe = OUT / "bounded-realpath.c", OUT / "bounded-realpath.exe"
    source.write_text(fixture, encoding="utf-8")
    run([str(compiler), "/nologo", "/O2", "/W3", "/std:c11", str(source),
         "/Fo" + str(OUT / "bounded-realpath.obj"), "/Fe" + str(exe)], env=env)
    run([str(exe)])


def native_tests(menu):
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    from build_x86_incremental import compiler_environment
    source = (ROOT / "android/host/files.c").read_text(encoding="utf-8")
    cwd = source[source.index("static char cwd["):source.index("const char *void_root_dir")]
    normalize_at = source.index("static int normalize(")
    normalize_end = source.index("/* Directory listings", normalize_at)
    cache_at = source.index("#define DIR_BUCKETS")
    cache_end = source.index("/* The port's own versions of game files")
    (OUT / "path-fixture.h").write_text(cwd + source[normalize_at:normalize_end] + source[cache_at:cache_end],
                                        encoding="utf-8")
    compiler, env, _ = compiler_environment()
    bounded_realpath(compiler, env)
    exe = OUT / "probe.exe"
    built = subprocess.run([str(compiler), "/nologo", "/O2", "/W3", "/std:c11", "/D_CRT_SECURE_NO_WARNINGS",
                            "/I" + str(OUT), "/I" + str(ROOT / "android/host"),
                            str(ROOT / "tests/translation_overlay_probe.c"),
                            "/Fo" + str(OUT / "probe.obj"), "/Fe" + str(exe)],
                           env=env, capture_output=True, text=True)
    (OUT / "probe-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(built.stdout + built.stderr)

    empty = OUT / "native/empty"
    (empty / "data").mkdir(parents=True, exist_ok=True)
    (empty / "bin/win32").mkdir(parents=True, exist_ok=True)
    (empty / "bin/win32/Game.exe").write_bytes(b"exe")
    (empty / "data/settings.xml").write_bytes(b"<settings/>")
    plain = probe(exe, empty, [
        r"lookup C:\Games\The Void\bin\win32\Game.exe",
        r"lookup C:\Games\The Void\data\settings.xml",
        r"lookup C:\Games\The Void\data\Properties\..\..\..\Windows\notepad.exe",
    ])
    assert all(row["overlay"] == 0 for row in plain)
    assert plain[0]["opens"] == 0 and plain[1]["opens"] == 0
    assert "notepad" not in plain[2]["host"].lower()
    # A fresh process: the normal walk has not already listed the game root.
    fast = probe(exe, empty, [
        r"lookup C:\Games\The Void\data\Properties\Strings\menu.txt",
        r"lookup C:\Games\The Void\data\Sounds\a.ogg",
        r"lookup C:\Games\The Void\data\Textures\Fonts\fontmain_16.ft",
    ])
    assert all(row["overlay"] == 0 for row in fast)
    assert fast[0]["opens"] == 1 and fast[1]["opens"] == 1 and fast[2]["opens"] == 1
    assert fast[0]["exists"] == 0

    game = OUT / "native/loose"
    (game / "data").mkdir(parents=True, exist_ok=True)
    (game / "PROPERTIES/Strings").mkdir(parents=True, exist_ok=True)
    (game / "PROPERTIES/Strings/menu.txt").write_bytes(menu)
    (game / "sounds").mkdir(exist_ok=True)
    (game / "sounds/agression_caterpillar#44.ogg").write_bytes(b"OggS-test")
    (game / "Textures/Fonts").mkdir(parents=True, exist_ok=True)
    (game / "Textures/Fonts/fontmain_16.ft").write_bytes(b"FONT")
    before = {
        "menu": sha((game / "PROPERTIES/Strings/menu.txt").read_bytes()),
        "ogg": sha((game / "sounds/agression_caterpillar#44.ogg").read_bytes()),
        "font": sha((game / "Textures/Fonts/fontmain_16.ft").read_bytes()),
    }
    rows = probe(exe, game, [
        r"lookup C:\Games\The Void\data\properties\strings\menu.txt",
        r"lookup C:\Games\The Void\bin\win32\Game.exe",
        r"lookup C:\Games\The Void\data\settings.xml",
        r"list C:\Games\The Void\data\SOUNDS",
        r"lookup C:\Games\The Void\data\Textures\Fonts\fontmain_16.ft",
        r"lookup C:\Games\The Void\data\..\PROPERTIES\Strings\menu.txt",
    ])
    assert rows[0]["overlay"] == 1 and rows[0]["exists"] == 1 and rows[0]["host"].endswith("/PROPERTIES/Strings/menu.txt")
    assert rows[1]["overlay"] == 0 and rows[2]["overlay"] == 0
    assert rows[1]["opens"] == rows[0]["opens"]
    assert rows[3]["overlay"] == 1 and rows[3]["exists"] == 1 and rows[3]["host"].endswith("/sounds")
    assert rows[3]["names"] == ["agression_caterpillar#44.ogg"]
    assert rows[4]["overlay"] == 1 and rows[4]["host"].endswith("/Textures/Fonts/fontmain_16.ft")
    assert rows[5]["overlay"] == 0
    assert before == {
        "menu": sha((game / "PROPERTIES/Strings/menu.txt").read_bytes()),
        "ogg": sha((game / "sounds/agression_caterpillar#44.ogg").read_bytes()),
        "font": sha((game / "Textures/Fonts/fontmain_16.ft").read_bytes()),
    }

    both = OUT / "native/both"
    (both / "data/Textures").mkdir(parents=True, exist_ok=True)
    (both / "data/Textures/kept.ft").write_bytes(b"kept")
    (both / "Textures").mkdir(exist_ok=True)
    (both / "Textures/root.ft").write_bytes(b"root")
    (both / "SOUNDS").mkdir(exist_ok=True)
    (both / "SOUNDS/from-root.ogg").write_bytes(b"root-sound")
    (both / "data/Sounds").mkdir(exist_ok=True)
    (both / "data/Sounds/from-data.ogg").write_bytes(b"data-sound")
    mixed = probe(exe, both, [
        r"lookup C:\Games\The Void\data\Textures\kept.ft",
        r"lookup C:\Games\The Void\data\Textures\root.ft",
        r"list C:\Games\The Void\data\Sounds",
        r"lookup C:\Games\The Void\data\Sounds\from-root.ogg",
    ])
    assert mixed[0]["overlay"] == 0 and mixed[0]["exists"] == 1 and "/data/" in mixed[0]["host"]
    assert mixed[1]["overlay"] == 0 and mixed[1]["exists"] == 0
    assert mixed[2]["names"] == ["from-data.ogg"]
    assert mixed[3]["overlay"] == 0 and mixed[3]["exists"] == 0

    outside = OUT / "native/outside"
    outside.mkdir(parents=True, exist_ok=True)
    (outside / "secret.txt").write_bytes(b"secret")
    linked = OUT / "native/linked"
    (linked / "data").mkdir(parents=True, exist_ok=True)
    (linked / "PROPERTIES").mkdir(exist_ok=True)
    (linked / "PROPERTIES/kept.txt").write_bytes(b"kept")
    link = linked / "PROPERTIES/Strings"
    if link.exists():
        subprocess.run(["cmd", "/c", "rmdir", str(link)], check=True, capture_output=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    jumped = probe(exe, linked, [r"lookup C:\Games\The Void\data\Properties\Strings\secret.txt"])
    assert jumped[0]["overlay"] == 0
    assert "outside" not in jumped[0]["host"].replace("\\", "/").lower()
    assert (outside / "secret.txt").read_bytes() == b"secret"
    root_link = OUT / "native/root-link"
    (root_link / "data").mkdir(parents=True, exist_ok=True)
    target = OUT / "native/root-link-target"
    target.mkdir(exist_ok=True)
    (target / "menu.txt").write_bytes(b"secret")
    root_properties = root_link / "PROPERTIES"
    if root_properties.exists():
        subprocess.run(["cmd", "/c", "rmdir", str(root_properties)], check=True, capture_output=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root_properties), str(target)], check=True, capture_output=True)
    rooted = probe(exe, root_link, [r"lookup C:\Games\The Void\data\Properties\menu.txt"])
    assert rooted[0]["overlay"] == 0 and "root-link-target" not in rooted[0]["host"].lower()
    assert (target / "menu.txt").read_bytes() == b"secret"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    menu_bytes = receipt()
    menu = OUT / "menu.txt"
    menu.write_bytes(menu_bytes)
    java_tests(menu)
    native_tests(menu_bytes)
    print("PASS translation overlay")


if __name__ == "__main__":
    main()
