#!/bin/bash
# check_cookies.sh

cd "$(dirname "$0")" || exit 1

if [ -f "cookies/headers.json" ]; then
    timestamp=$(jq -r '.timestamp' cookies/headers.json)
    timestamp=${timestamp%.*}
    current_time=$(date +%s)
    age=$((current_time - timestamp))

    if [ $age -lt 86400 ]; then
        echo "✅ Cookies свежие ($(($age / 3600))ч назад)"
        exit 0
    else
        echo "⚠️ Cookies старые ($(($age / 3600))ч назад)"
        exit 1
    fi
else
    echo "❌ headers.json не найден"
    exit 1
fi
