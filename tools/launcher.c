/* FAI 工具原生启动器
 * 定位项目根目录（.app 通常放在项目文件夹里），启动 .venv 中的 Python。
 * 找不到环境时向上级目录搜索，并写日志。 */
#include <mach-o/dyld.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void logf(const char *fmt, ...) {
    const char *home = getenv("HOME");
    if (!home) home = "/Users/apple";
    char p[4096];
    snprintf(p, sizeof(p), "%s/Library/Logs/FAI标注提取工具.launcher.log", home);
    FILE *f = fopen(p, "a");
    if (!f) return;
    va_list ap;
    va_start(ap, fmt);
    vfprintf(f, fmt, ap);
    va_end(ap);
    fprintf(f, "\n");
    fclose(f);
}

static int has_env(const char *root) {
    char py[4608], mainpy[4608];
    snprintf(py, sizeof(py), "%s/.venv/bin/python", root);
    snprintf(mainpy, sizeof(mainpy), "%s/fai_app/main.py", root);
    return access(py, X_OK) == 0 && access(mainpy, R_OK) == 0;
}

static void strip_last(char *p) {
    char *s = strrchr(p, '/');
    if (s) *s = '\0';
}

int main(int argc, char **argv) {
    char raw[4096], resolved[4096];
    uint32_t size = sizeof(raw);
    if (_NSGetExecutablePath(raw, &size) != 0) return 1;
    if (!realpath(raw, resolved)) return 1;
    strip_last(resolved); /* MacOS */
    strip_last(resolved); /* Contents */
    strip_last(resolved); /* .app 根目录 */
    logf("bundle=%s", resolved);

    char root[4608];
    strcpy(root, resolved);
    strip_last(root); /* 项目根目录（.app 放在项目文件夹内） */
    if (has_env(root)) {
        logf("found=%s", root);
    } else {
        /* 向上搜索 5 层 */
        char cand[4608];
        strcpy(cand, resolved);
        int ok = 0;
        for (int i = 0; i < 5; i++) {
            strip_last(cand);
            if (has_env(cand)) {
                strcpy(root, cand);
                ok = 1;
                break;
            }
        }
        if (!ok) {
            /* 桌面项目默认位置兜底 */
            const char *home = getenv("HOME");
            if (home) {
                snprintf(cand, sizeof(cand), "%s/Desktop/FAI标注提取工具开发", home);
                if (has_env(cand)) {
                    strcpy(root, cand);
                    ok = 1;
                }
            }
        }
        if (!ok) {
            logf("not-found; tried=%s", resolved);
            system("osascript -e 'display dialog \"FAI 工具依赖未安装，请先运行「安装环境.command」\" buttons {\"好\"} default button 1'");
            return 1;
        }
        logf("found=%s", root);
    }

    if (chdir(root) != 0) {
        logf("chdir-failed=%s", root);
        return 1;
    }
    char py[4608], mainpy[4608];
    snprintf(py, sizeof(py), "%s/.venv/bin/python", root);
    snprintf(mainpy, sizeof(mainpy), "%s/fai_app/main.py", root);
    int n = argc + 1;
    char **args = calloc((size_t)n + 1, sizeof(char *));
    args[0] = py;
    args[1] = mainpy;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];
    execv(py, args);
    logf("exec-failed=%s", py);
    return 1;
}
