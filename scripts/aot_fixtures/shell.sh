#!/bin/sh
set -eu
mode=$1
case "$mode" in
 shell)
  dir=$(mktemp -d /tmp/r73-shell.XXXXXX)
  trap 'rm -rf "$dir"' EXIT
  seq 1 5000 > "$dir/numbers"
  test "$(wc -l < "$dir/numbers")" -eq 5000
  sort -nr "$dir/numbers" > "$dir/sorted"
  test "$(head -1 "$dir/sorted")" = 5000
  gzip -c "$dir/numbers" > "$dir/a.gz"
  gzip -dc "$dir/a.gz" > "$dir/restored"
  cmp "$dir/numbers" "$dir/restored"
  tar cf "$dir/a.tar" -C "$dir" numbers
  mkdir "$dir/out";tar xf "$dir/a.tar" -C "$dir/out"
  cmp "$dir/numbers" "$dir/out/numbers"
  sum=0;i=1;while [ "$i" -le 500 ];do sum=$((sum+i));i=$((i+1));done
  test "$sum" = 125250
  test "$(awk '{s+=$1} END {print s}' "$dir/numbers")" = 12502500
  echo R73_FIXTURE_OK shell
  ;;
 pcre)
  dir=$(mktemp -d /tmp/r73-pcre.XXXXXX)
  trap 'rm -rf "$dir"' EXIT
  cd "$dir";git init -q
  python3 -c 'from pathlib import Path;Path("rows.txt").write_text("".join("row_%04d value=%d\n"%(i,i%17) for i in range(10000)))'
  git add rows.txt;git -c user.name=R73 -c user.email=r73@localhost commit -qm fixture
  for i in 1 2 3;do
   git grep -P '^row_\d{4}\s+value=\d+$' > found
   test "$(wc -l < found)" -eq 10000
   rg -P 'value=(?:1[0-6]|[0-9])$' rows.txt > found
   test "$(wc -l < found)" -eq 10000
   git log -1 --pretty=format:%s > message;test "$(cat message)" = fixture
  done
  echo R73_FIXTURE_OK pcre
  ;;
 ssh)
  host=127.0.0.1;port=42373
  cmd="ssh -p $port -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/root/.ssh/known_hosts -o ConnectTimeout=8"
  test "$($cmd root@$host 'printf R73_REMOTE_OK')" = R73_REMOTE_OK
  test "$($cmd -i /root/.ssh/id_rsa root@$host 'printf R73_RSA_OK')" = R73_RSA_OK
  python3 -c 'from pathlib import Path;Path("/tmp/r73/blob").write_bytes(bytes(range(256))*512)'
  for option in '' -O;do
   scp $option -q -P "$port" -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/root/.ssh/known_hosts /tmp/r73/blob root@$host:/tmp/r73-upload
   scp $option -q -P "$port" -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/root/.ssh/known_hosts root@$host:/tmp/r73-upload /tmp/r73/download
   cmp /tmp/r73/blob /tmp/r73/download
  done
  echo R73_FIXTURE_OK ssh
  ;;
 *) echo 'unknown R73 fixture' >&2;exit 2 ;;
esac
