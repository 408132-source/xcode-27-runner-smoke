/* Public HOST regression: guest uname hostname is bounded to UNAME_LENGTH. */
#include <assert.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#define UNAME_LENGTH 65
struct guest_uname { char hostname[UNAME_LENGTH]; };
static void copy_hostname(struct guest_uname *u, const char *hostname) {
    memset(u, 0, sizeof(*u));
    snprintf(u->hostname, sizeof(u->hostname), "%s", hostname ? hostname : "");
}
int main(void) {
    for (size_t n = 0; n <= 1024; n++) {
        char source[1025];
        memset(source, 'X', n);
        source[n] = '\0';
        struct guest_uname value;
        copy_hostname(&value, source);
        char *end = memchr(value.hostname, '\0', sizeof(value.hostname));
        assert(end != NULL);
        size_t used = (size_t)(end - value.hostname);
        assert(used == (n < UNAME_LENGTH ? n : UNAME_LENGTH - 1));
        assert(value.hostname[UNAME_LENGTH - 1] == '\0');
        assert(memcmp(value.hostname, source, used) == 0);
    }
    struct guest_uname empty;
    copy_hostname(&empty, NULL);
    assert(empty.hostname[0] == '\0');
    return 0;
}
