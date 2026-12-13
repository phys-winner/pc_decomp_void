"""Exercise the actual Java migration and GLES-only launcher specification."""
import json
from pathlib import Path
import subprocess
import tempfile
import os

root = Path(__file__).resolve().parents[1]
spec = json.loads((root / 'android/port.json').read_text(encoding='utf-8'))
assert spec['renderers']['default'] == 'gles'
assert [m['id'] for m in spec['renderers']['modes']] == ['gles']
assert all(d['renderers'] == ['gles'] for d in spec['distributions'])
java = Path(os.environ.get('JAVA_HOME', r'C:\Portable\jdk-24.0.1')) / 'bin'
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    files = {
        'android/content/Context.java': 'package android.content; public class Context {}',
        'org/thevoid/port/launcher/State.java': '''package org.thevoid.port.launcher;
import java.util.Properties; import java.util.function.Consumer;
class State { static final String CHOICES="choices"; static Properties data=new Properties();
static boolean update(android.content.Context c,String n,Consumer<Properties> f){f.accept(data);return true;} }''',
        'org/thevoid/port/launcher/Test.java': '''package org.thevoid.port.launcher;
public class Test { public static void main(String[] args) {
for(String v:new String[]{"vulkan","vulkan-turnip","turnip","vulkan-panvk","panvk"}) {
 State.data.setProperty("renderer.void",v); State.data.setProperty("renderer.tension",v);
 RendererMigration.migrate(null);
 for(String k:new String[]{"renderer.void","renderer.tension"})
  if(!"gles".equals(State.data.getProperty(k))) throw new AssertionError(k+" "+v);
}
State.data.setProperty("renderer.void","gles"); RendererMigration.migrate(null);
if(!"gles".equals(State.data.getProperty("renderer.void"))) throw new AssertionError();
} }'''
    }
    for name, content in files.items():
        path = tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    source = root / 'android/app/src/org/thevoid/port/launcher/RendererMigration.java'
    subprocess.run([str(java / 'javac'), '-encoding', 'UTF-8', '-d', str(tmp), str(source), *[str(tmp / p) for p in files]], check=True)
    subprocess.run([str(java / 'java'), '-cp', str(tmp), 'org.thevoid.port.launcher.Test'], check=True)
print('PASS: GLES-only specification and five stored Vulkan IDs migrated for both editions')
