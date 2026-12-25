#!/bin/zsh
cd "${0:A:h}"
./install-app.sh
result=$?
if (( result != 0 )); then
    print -u2 'Installation stopped. See the message above.'
fi
exit "$result"
