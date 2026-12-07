# /// script
# requires-python = ">=3.11"
#
# [tool.uvcron]
# schedule = "0 7 * * 1"
# timezone = "UTC"
# target = "github"
# setup = ["npm install -g @anthropic-ai/claude-code@2.1.326"]
#
# [tool.uvcron.secrets]
# ANTHROPIC_API_KEY = { help = "Anthropic API key for claude -p", pattern = "^sk-ant-" }
# ///
import subprocess

print(subprocess.run(["claude", "-p", "Say hi", "--tools", ""], text=True, check=True))
