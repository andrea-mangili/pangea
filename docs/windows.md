# Pangea on Windows

Pangea runs on Windows inside **Ubuntu on WSL2**. WSL2 is a small Linux
machine built into Windows: Pangea and Claude Code run there, and you keep
working in VS Code on Windows. Pangea does not run natively on Windows.

It takes about 15 minutes, once.

## 1. Install Ubuntu (WSL2)

Open **PowerShell as administrator** and run:

```powershell
wsl --install -d Ubuntu
```

Restart Windows when asked. On the first start, Ubuntu asks for a user name
and a password: pick them (they are only for this Linux machine).

*Why: this gives you the Linux system Pangea is tested on.*

## 2. Install the tools inside Ubuntu

Open **Ubuntu** from the Start menu and run:

```bash
sudo apt update && sudo apt install -y git python3
```

*Why: Pangea needs git and Python 3.10 or newer; Ubuntu ships a recent Python.*

## 3. Install Claude Code inside Ubuntu

Still in Ubuntu:

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

Then run `claude` once and log in.

*Why: Claude Code must run in the same system as the brain, so its hooks
and scripts work.*

## 4. Install your brain

Still in Ubuntu, in your Linux home folder (not under `/mnt/c`):

```bash
cd ~
git clone https://github.com/andrea-mangili/pangea.git
python3 pangea/install.py --target ~/my-brain --owner <YourName> --brain-name my-brain --profile <profile>
```

Choose the profile, there is no default: `personal` is a life brain with career and tasks
skills, `company` a shared project brain. For a work or research brain, leave out `--profile`
and use `--brain-kind personal` (or `shared` for a team). `pangea/INSTALL.md` explains the
choice, and how to change it later in place.

*Why: files under `/mnt/c` are Windows files seen through a bridge: slower,
and they lose the Linux permissions the brain's scripts need.*

## 5. Open it in VS Code

Install [VS Code](https://code.visualstudio.com/) on Windows and its **WSL**
extension. Then, in Ubuntu:

```bash
cd ~/my-brain && code .
```

VS Code opens on Windows, connected to the brain in Ubuntu. Start Claude
Code from VS Code's terminal (it is an Ubuntu terminal) or from its
Claude Code extension.

*Why: you work in a normal Windows window while everything runs in Linux.*

## Using a full virtual machine instead

Any Ubuntu virtual machine (VirtualBox, VMware, Hyper-V) works the same:
follow steps 2 to 4 inside it. WSL2 is lighter and is the tested path.
