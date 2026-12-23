# Owner 2026-12-23: a GitHub Actions runner on the owner's PC (Docker Desktop), label "pc". Jobs run here when the PC
# is on (no GitHub minutes used); the Cloudflare clock sends them to GitHub's machines when it is off.
# Same tools as GitHub's ubuntu-latest that the bot uses: Python 3.12, Chrome, ffmpeg, Hindi + emoji fonts.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive TZ=Asia/Kolkata RUNNER_ALLOW_RUNASROOT=1
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq tzdata sudo python3 python3-venv python3-pip ffmpeg \
      fonts-noto-core fonts-noto-color-emoji fonts-noto-extra fontconfig libicu74 libkrb5-3 zlib1g gnupg \
 && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor -o /usr/share/keyrings/google.gpg \
 && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google.gpg] http://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google.list \
 && apt-get update && apt-get install -y --no-install-recommends google-chrome-stable \
 && rm -rf /var/lib/apt/lists/* && fc-cache -f
WORKDIR /runner
RUN V=$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest | jq -r .tag_name | sed 's/^v//') \
 && curl -fsSL -o r.tgz "https://github.com/actions/runner/releases/download/v${V}/actions-runner-linux-x64-${V}.tar.gz" \
 && tar xzf r.tgz && rm r.tgz && ./bin/installdependencies.sh
# setup-python puts Python where GitHub's machines have it, so the bot's paths are the same
ENV AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache RUNNER_TOOL_CACHE=/opt/hostedtoolcache
COPY start.sh /start.sh
RUN chmod +x /start.sh
CMD ["/start.sh"]
