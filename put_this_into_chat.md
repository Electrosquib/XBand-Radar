Added environment variable ESP_IDF_VERSION = 6.0
Added environment variable IDF_TOOLS_PATH = /Users/levifarinas/.espressif/tools
Added environment variable IDF_COMPONENT_LOCAL_STORAGE_URL = file:///Users/levifarinas/.espressif/tools
Added environment variable IDF_PATH = /Users/levifarinas/.espressif/v6.0.2/esp-idf
Added environment variable ESP_ROM_ELF_DIR = /Users/levifarinas/.espressif/tools/esp-rom-elfs/20241011/
Added environment variable OPENOCD_SCRIPTS = /Users/levifarinas/.espressif/tools/openocd-esp32/v0.12.0-esp32-20260424/openocd-esp32/share/openocd/scripts
Added environment variable IDF_PYTHON_ENV_PATH = /Users/levifarinas/.espressif/tools/python/v6.0.2/venv
Added environment variable ESP_CLANG_LIBS_PATH = /Users/levifarinas/.espressif/tools/esp-clang-libs/esp-20.1.1_20250829/esp-clang/lib
Added proper directory to PATH
Activated virtual environment at /Users/levifarinas/.espressif/tools/python/v6.0.2/venv
Registered idf.py tab completion (zsh).
Environment setup complete for the current shell session.
These changes will be lost when you close this terminal.
You are now using IDF version 6.0.2.
eim select v6.0.2
Added environment variable ESP_IDF_VERSION = 6.0
Added environment variable IDF_TOOLS_PATH = /Users/levifarinas/.espressif/tools
Added environment variable IDF_COMPONENT_LOCAL_STORAGE_URL = file:///Users/levifarinas/.espressif/tools
Added environment variable IDF_PATH = /Users/levifarinas/.espressif/v6.0.2/esp-idf
Added environment variable ESP_ROM_ELF_DIR = /Users/levifarinas/.espressif/tools/esp-rom-elfs/20241011/
Added environment variable OPENOCD_SCRIPTS = /Users/levifarinas/.espressif/tools/openocd-esp32/v0.12.0-esp32-20260424/openocd-esp32/share/openocd/scripts
Added environment variable IDF_PYTHON_ENV_PATH = /Users/levifarinas/.espressif/tools/python/v6.0.2/venv
Added environment variable ESP_CLANG_LIBS_PATH = /Users/levifarinas/.espressif/tools/esp-clang-libs/esp-20.1.1_20250829/esp-clang/lib
Added proper directory to PATH
Activated virtual environment at /Users/levifarinas/.espressif/tools/python/v6.0.2/venv
Registered idf.py tab completion (zsh).
Environment setup complete for the current shell session.
These changes will be lost when you close this terminal.
You are now using IDF version 6.0.2.
 source /Users/levifarinas/Documents/XBand-Radar/.venv/bin/activate
eim select v6.0.2
(venv) levifarinas@dhcp-168-105-227-249 XBand-Radar %  source /Users/levifarinas/Documents/XBand-Radar/.venv/bin/activate
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git add .
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git commit -m "envelope bp"
[master d11af43] envelope bp
 7 files changed, 8550 insertions(+)
 create mode 100644 envelope_bp.ipynb
 create mode 100644 manual_sar_20261008_092729_340114.csv
 create mode 100644 manual_sar_20261008_101323_782517.csv
 create mode 100644 manual_sar_20261008_101323_782517_ranges_m.csv
 create mode 100644 manual_sar_20261008_102211_953480.csv
 create mode 100644 manual_sar_20261008_102211_953480_ranges_m.csv
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git push origin main
error: src refspec main does not match any
error: failed to push some refs to 'https://github.com/Electrosquib/XBand-Radar.git'
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git push origin master
Enumerating objects: 10, done.
Counting objects: 100% (10/10), done.
Delta compression using up to 8 threads
Compressing objects: 100% (8/8), done.
Writing objects: 100% (8/8), 15.87 MiB | 5.27 MiB/s, done.
Total 8 (delta 1), reused 0 (delta 0), pack-reused 0 (from 0)
remote: Resolving deltas: 100% (1/1), completed with 1 local object.
To https://github.com/Electrosquib/XBand-Radar.git
   2c5bb6a..d11af43  master -> master
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git add .
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git commit -m "made Data directory"
[master 2a230f6] made Data directory
 6 files changed, 0 insertions(+), 0 deletions(-)
 create mode 100644 .DS_Store
 rename manual_sar_20261008_092729_340114.csv => Data/manual_sar_20261008_092729_340114.csv (100%)
 rename manual_sar_20261008_101323_782517.csv => Data/manual_sar_20261008_101323_782517.csv (100%)
 rename manual_sar_20261008_101323_782517_ranges_m.csv => Data/manual_sar_20261008_101323_782517_ranges_m.csv (100%)
 rename manual_sar_20261008_102211_953480.csv => Data/manual_sar_20261008_102211_953480.csv (100%)
 rename manual_sar_20261008_102211_953480_ranges_m.csv => Data/manual_sar_20261008_102211_953480_ranges_m.csv (100%)
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % git push origin master
Enumerating objects: 5, done.
Counting objects: 100% (5/5), done.
Delta compression using up to 8 threads
Compressing objects: 100% (4/4), done.
Writing objects: 100% (4/4), 909 bytes | 909.00 KiB/s, done.
Total 4 (delta 1), reused 0 (delta 0), pack-reused 0 (from 0)
remote: Resolving deltas: 100% (1/1), completed with 1 local object.
To https://github.com/Electrosquib/XBand-Radar.git
   d11af43..2a230f6  master -> master
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % gh
Work seamlessly with GitHub from the command line.

USAGE
  gh <command></command> <subcommand></subcommand> [flags]

CORE COMMANDS
  auth:          Authenticate gh and git with GitHub
  browse:        Open repositories, issues, pull requests, and more in the browser
  codespace:     Connect to and manage codespaces
  discussion:    Work with GitHub Discussions (preview)
  gist:          Manage gists
  issue:         Manage issues
  org:           Manage organizations
  pr:            Manage pull requests
  project:       Work with GitHub Projects.
  release:       Manage releases
  repo:          Manage repositories
  skill:         Install and manage agent skills (preview)

GITHUB ACTIONS COMMANDS
  cache:         Manage GitHub Actions caches
  run:           View details about workflow runs
  workflow:      View details about GitHub Actions workflows

ALIAS COMMANDS
  co:            Alias for "pr checkout"

ADDITIONAL COMMANDS
  agent-task:    Work with agent tasks (preview)
  alias:         Create command shortcuts
  api:           Make an authenticated GitHub API request
  attestation:   Work with artifact attestations
  completion:    Generate shell completion scripts
  config:        Manage configuration for gh
  copilot:       Run the GitHub Copilot CLI (preview)
  extension:     Manage gh extensions
  gpg-key:       Manage GPG keys
  label:         Manage labels
  licenses:      View third-party license information
  preview:       Execute previews for gh features
  ruleset:       View info about repo rulesets
  search:        Search for repositories, issues, and pull requests
  secret:        Manage GitHub secrets
  ssh-key:       Manage SSH keys
  status:        Print information about relevant issues, pull requests, and notifications across repositories
  variable:      Manage GitHub Actions variables

HELP TOPICS
  accessibility: Learn about GitHub CLI's accessibility experiences
  actions:       Learn about working with GitHub Actions
  environment:   Environment variables that can be used with gh
  exit-codes:    Exit codes used by gh
  formatting:    Formatting options for JSON data exported from gh
  mintty:        Information about using gh with MinTTY
  reference:     A comprehensive reference of all gh commands
  telemetry:     Information about telemetry in gh

FLAGS
  --help      Show help for command
  --version   Show gh version

EXAMPLES
  $ gh issue create
  $ gh repo clone cli/cli
  $ gh pr checkout 321

LEARN MORE
  Use `gh <command> <subcommand> --help` for more information about a command.
  Read the manual at https://cli.github.com/manual
  Learn about exit codes using `gh help exit-codes`
  Learn about accessibility experiences using `gh help accessibility`

(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % #brew install gh git
zsh: command not found: #brew
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % gh auth login
? Where do you use GitHub? GitHub.com
? What is your preferred protocol for Git operations on this host? HTTPS
? Authenticate Git with your GitHub credentials? Yes
? How would you like to authenticate GitHub CLI? Login with a web browser

! First copy your one-time code: 5AA3-A6D2
Press Enter to open https://github.com/login/device in your browser... ^C
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar % if ur on windows u can use wsl
if>
(.venv) levifarinas@dhcp-168-105-227-249 XBand-Radar %



python -m venv .venv

.venv/bin/activate

pip install -r requirements.txt

inside jupyter: 

cmd+shift+p -> select jupyter interpreter (install jupter extension first)
