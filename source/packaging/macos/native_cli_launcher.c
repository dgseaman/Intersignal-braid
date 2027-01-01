/* Native companion launcher. Code signatures live in Mach-O, not script xattrs. */
#define _DARWIN_C_SOURCE 1
#include <mach-o/dyld.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int failure(const char *action, int error)
{
    fprintf(stderr, "Braid CLI could not start: %s: %s\n", action, strerror(error));
    return error == ENOENT ? 127 : 126;
}

int main(int argc, char **argv)
{
    static const char launcher_suffix[] = "/Contents/MacOS/braid-client";
    static const char companion_suffix[] = "/Contents/Resources/BraidCLI/braid-client";
    uint32_t capacity = 0;
    char probe;
    if (argc < 1 || _NSGetExecutablePath(&probe, &capacity) != -1 || capacity == 0) {
        return failure("locate native launcher", EINVAL);
    }
    char *executable_path = malloc(capacity);
    if (executable_path == NULL) {
        return failure("allocate executable path", ENOMEM);
    }
    if (_NSGetExecutablePath(executable_path, &capacity) != 0) {
        free(executable_path);
        return failure("read native launcher path", EINVAL);
    }
    char *resolved = realpath(executable_path, NULL);
    free(executable_path);
    if (resolved == NULL) {
        return failure("resolve native launcher path", errno);
    }
    size_t length = strlen(resolved);
    size_t suffix_length = sizeof(launcher_suffix) - 1;
    if (length <= suffix_length || strcmp(resolved + length - suffix_length, launcher_suffix) != 0) {
        free(resolved);
        return failure("launcher must remain in its application bundle", EINVAL);
    }
    size_t root_length = length - suffix_length;
    if (root_length < 4 || strncmp(resolved + root_length - 4, ".app", 4) != 0 ||
            root_length > SIZE_MAX - sizeof(companion_suffix)) {
        free(resolved);
        return failure("invalid application bundle path", EINVAL);
    }
    char *companion_path = malloc(root_length + sizeof(companion_suffix));
    if (companion_path == NULL) {
        free(resolved);
        return failure("allocate companion path", ENOMEM);
    }
    memcpy(companion_path, resolved, root_length);
    memcpy(companion_path + root_length, companion_suffix, sizeof(companion_suffix));
    char *companion = realpath(companion_path, NULL);
    free(companion_path);
    if (companion == NULL) {
        int error = errno;
        free(resolved);
        return failure("resolve bundled companion CLI", error);
    }
    if (strncmp(companion, resolved, root_length) != 0 || companion[root_length] != '/' ||
            strcmp(companion, resolved) == 0) {
        free(companion);
        free(resolved);
        return failure("companion CLI must remain inside its application bundle", EINVAL);
    }
    free(resolved);
    /* execv preserves arguments after argv[0], the environment, and open stdio.
       The actual program path becomes argv[0], as with the former shell exec. */
    argv[0] = companion;
    execv(companion, argv);
    int error = errno;
    free(companion);
    return failure("execute bundled companion CLI", error);
}
