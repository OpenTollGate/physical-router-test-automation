/* A stand-in for tollgate-rs's three daemons, for dry runs of the rail's scripts on a host without a
 * gateway: each one reads its yaml like the real one and opens the sockets the scripts talk to.
 *   mintd      the private HTTP port from mint.yaml (`private:` -> `listen:`): answers 200 to anything
 *   merchantd  `socket:` and `control:` from merchant.yaml: the control socket answers a snapshot in
 *              its envelope {"status":"ok","data":{…}} (merchant.rs: Response is tagged by status)
 *   tollgated  `control_socket:` from tollgate.yaml: answers the snapshot bare (control.rs writes
 *              `data` alone), which is why the rail's scripts read `peers` at the top of it
 * The snapshot says what a paid buyer looks like: one peer with a session up, vouchers of one mint
 * held (FAKE_HOLD_MINT). Like the real one, a caller that says nothing gets the answer after 150 ms.
 * Two hooks of the 8-hour rail's dry run (selftest/parts/8h.sh), unset everywhere else:
 *   FAKE_SNAPSHOT_FILE  tollgated answers every connection with this file's content (the snapshot the dry
 *                       run wants to show at that moment); a file that cannot be read: no answer at all
 *   FAKE_ROOT           a payload path the yaml names under /tmp/tg-v2 is used under this directory
 *                       instead (the host has no /tmp/tg-v2; the dry run's gateway lives in a namespace)
 *   FAKE_ENFORCER_HOOK  tollgated runs "HOOK start CONFIG" once it has its config and "HOOK stop" when it
 *                       exits on SIGTERM/SIGINT/SIGHUP (the hook is selftest/nodefs/enforce.sh: the
 *                       enforcer's nftables table and shaper); a kill -9 leaves both, as on the real node
 * Build: gcc -O1 -Wall -Wextra -o NAME faked.c   (three copies: tollgated, mintd, merchantd; chosen by argv[0]) */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

static char *yval(const char *file, const char *after, const char *key, char *out) { /* "key: "value"" */
  static char line[512];
  int in = !*after;
  FILE *f = fopen(file, "r");
  if (!f) return NULL;
  while (fgets(line, sizeof line, f)) {
    if (*after && strncmp(line, after, strlen(after)) == 0) { in = 1; continue; }
    if (!in) continue;
    char *p = strstr(line, key);
    if (!p || !(p = strchr(p, '"'))) continue;
    char *q = strchr(p + 1, '"');
    if (!q) continue;
    *q = 0; strcpy(out, p + 1); fclose(f); return out;
  }
  fclose(f); return NULL;
}
static const char *froot, *snapfile; /* FAKE_ROOT, FAKE_SNAPSHOT_FILE: the header */

static const char *path(const char *p) { /* a path the yaml names: under FAKE_ROOT when it is the payload's */
  static char b[1024];
  if (!froot || strncmp(p, "/tmp/tg-v2", 10) != 0) return p;
  snprintf(b, sizeof b, "%s%s", froot, p + 10);
  return b;
}
static char snapbuf[65536];
static const char *snapshot(const char *fallback) { /* FAKE_SNAPSHOT_FILE's content, its newlines off */
  FILE *f; size_t n;
  if (!snapfile) return fallback;
  if (!(f = fopen(snapfile, "r"))) return NULL;
  n = fread(snapbuf, 1, sizeof snapbuf - 1, f); fclose(f);
  while (n && snapbuf[n - 1] == '\n') n--;
  snapbuf[n] = 0; return snapbuf;
}
static int unix_listen(const char *path) {
  struct sockaddr_un a = {0}; a.sun_family = AF_UNIX; strncpy(a.sun_path, path, sizeof a.sun_path - 1); unlink(path);
  int s = socket(AF_UNIX, SOCK_STREAM, 0);
  if (bind(s, (struct sockaddr *)&a, sizeof a) < 0 || listen(s, 8) < 0) { perror(path); exit(1); }
  return s;
}
static int tcp_listen(const char *hostport) {
  char host[64] = ""; int port = 0;
  sscanf(hostport, "%63[^:]:%d", host, &port);
  struct sockaddr_in a = {0}; a.sin_family = AF_INET; a.sin_port = htons(port); inet_pton(AF_INET, host, &a.sin_addr);
  int s = socket(AF_INET, SOCK_STREAM, 0), one = 1; setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
  if (bind(s, (struct sockaddr *)&a, sizeof a) < 0 || listen(s, 8) < 0) { perror(hostport); exit(1); }
  return s;
}
static volatile sig_atomic_t stopping;   /* a signal came: finish the answer in hand, then stop */
static void on_signal(int sig) { (void)sig; stopping = 1; }
static const char *hook;                 /* FAKE_ENFORCER_HOOK: the header */
static void enforce(const char *cfg, const char *action) { /* outside the handler: the real enforcer's work */
  char cmd[1200];
  if (!hook || !*hook) return;
  snprintf(cmd, sizeof cmd, "%s %s '%s'", hook, action, cfg);
  if (system(cmd) != 0) fprintf(stderr, "faked: the enforcer hook did not end well: %s\n", cmd);
}
static int serve(int s, const char *answer, int http) {   /* 0 never (it loops), 77 when a signal stopped it */
  char buf[8192];
  for (;;) {
    int c;
    const char *a;
    if (stopping) return 77;
    c = accept(s, 0, 0);
    if (c < 0) continue;
    if (http) {
      if (read(c, buf, sizeof buf) > 0) dprintf(c, "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}");
    } else {
      struct timeval tv = {0, 150000}; setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
      if (read(c, buf, sizeof buf) < 0) { /* a caller that says nothing: the answer goes out anyway */ }
      a = snapshot(answer);
      if (a) dprintf(c, "%s\n", a);
    }
    close(c);
  }
}
int main(int argc, char **argv) {
  char v[512], w[512];
  int rc;
  const char *cfg = argc > 2 ? argv[2] : "", *mint = getenv("FAKE_HOLD_MINT");
  const char *name = strrchr(argv[0], '/'); name = name ? name + 1 : argv[0];
  froot = getenv("FAKE_ROOT"); snapfile = getenv("FAKE_SNAPSHOT_FILE");
  if (!mint) mint = "http://198.51.100.61:3338";
  char *data = malloc(2048), *envelope = malloc(2560);
  snprintf(data, 2048, "{\"uptime_ms\":1000,\"peers\":[{\"pubkey\":\"02aa\",\"phase\":\"established\","
                       "\"access\":\"active\",\"shaped_rate\":3125000,\"bought_reserved_rate\":3125000,"
                       "\"budget_expires_in_ms\":25000,\"reported_balance\":{\"remaining\":123456,\"expires_in_ms\":25000},"
                       "\"from_payer\":0,\"to_payer\":0}],"
                       "\"holdings\":[{\"mint\":\"%s\",\"unit\":\"byte\",\"amount\":123456,\"kind\":\"proof\"}]}", mint);
  snprintf(envelope, 2560, "{\"status\":\"ok\",\"data\":%s}", data);
  if (!strcmp(name, "mintd")) { if (!yval(cfg, "private:", "listen:", v)) return 1; serve(tcp_listen(v), 0, 1); }
  else if (!strcmp(name, "merchantd")) {
    if (!yval(cfg, "", "socket:", v) || !yval(cfg, "", "control:", w)) return 1;
    if (fork() == 0) serve(unix_listen(path(w)), envelope, 0); /* the control socket */
    serve(unix_listen(path(v)), envelope, 0);
  }
  else if (!strcmp(name, "tollgated")) {
    struct sigaction sa = {0};   /* no SA_RESTART: a signal interrupts accept() and read() */
    if (!yval(cfg, "", "control_socket:", v)) return 1;
    sa.sa_handler = on_signal;
    sigaction(SIGTERM, &sa, 0); sigaction(SIGINT, &sa, 0); sigaction(SIGHUP, &sa, 0);
    hook = getenv("FAKE_ENFORCER_HOOK");
    enforce(cfg, "start");
    rc = serve(unix_listen(path(v)), data, 0);
    enforce("", "stop");   /* a clean exit: the real enforcer drops its table and its qdisc */
    _exit(rc == 77 ? 0 : rc);
  }
  else return 2;
}
