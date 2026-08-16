#!/bin/bash
exec 3<>/dev/tcp/127.0.0.1/48888 2>/dev/null || {
    echo "No running reminder instance found on port 48888."
    exit 1
}
exec 3>&-
echo "Stop signal sent."
exit 0
