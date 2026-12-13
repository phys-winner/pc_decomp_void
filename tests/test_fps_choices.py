from pathlib import Path
import subprocess
import tempfile

source = Path('android/app/src/org/thevoid/port/Settings.java').read_text(encoding='utf-8')
start = source.index('    static int[] fpsChoices(')
end = source.index('    static int[] refreshRates(', start)
methods = source[start:end]
program = '''import java.util.Arrays;
class FpsChoicesTest {
''' + methods + '''
    static void check(int[] modes, int[] expected, int def) {
        int[] actual = fpsChoices(modes);
        if (!Arrays.equals(actual, expected) || selectLimit(actual, 0) != def)
            throw new AssertionError(Arrays.toString(actual));
    }
    public static void main(String[] args) {
        check(new int[]{60, 90, 120}, new int[]{20, 30, 40, 45, 60, 90, 120}, 60);
        check(new int[]{60}, new int[]{20, 30, 60}, 60);
        check(new int[]{144, 120, 60}, new int[]{20, 30, 40, 48, 60, 72, 120, 144}, 60);
        int[] modes = {60, 90, 120};
        if (modeForLimit(modes, 40) != 120 || modeForLimit(modes, 45) != 90
                || modeForLimit(modes, 30) != 60 || modeForLimit(modes, 20) != 60)
            throw new AssertionError("mode selection");
        int[] rates = fpsChoices(new int[]{90});
        if (selectLimit(rates, 80) != 45 || selectLimit(rates, 0) != 45)
            throw new AssertionError();
    }
}
'''
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / 'FpsChoicesTest.java'
    path.write_text(program, encoding='utf-8')
    subprocess.run(['javac', str(path)], check=True)
    subprocess.run(['java', '-cp', tmp, 'FpsChoicesTest'], check=True)
print('PASS: frame limit choices and default')
