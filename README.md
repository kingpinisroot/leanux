<h1 align="center">Leanux</h1>

<p align="center">
  <strong>Plain language in. Raw shell command out.</strong>
  <br />
  <sub>Your intent, translated into Linux commands. No chat bloat. Just command-line productivity.</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Linux-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux" />
  <img src="https://img.shields.io/badge/Shell-Bash-4EAA25?style=for-the-badge&logo=gnubash&logoColor=white" alt="Bash" />
  <img src="https://img.shields.io/badge/Interface-GTK4-5796D8?style=for-the-badge&logo=gtk&logoColor=white" alt="GTK4" />
  <img src="https://img.shields.io/badge/Status-In_Development-orange?style=for-the-badge" alt="In Development" />
</p>

---

# ❓ What is Leanux?

Linux is powerful. Its command-line tools are even more powerful.

But knowing what you want to do and knowing the exact command to do it are two different things.

Need to find large files? Inspect a process? Search through hundreds of files? Synchronize directories with specific exclusions?

You shouldn’t have to dig through endless documentation just to remember the right flags.

Leanux bridges that gap.

Describe your task in natural language. Leanux generates the corresponding Linux command, ready for you to review and copy.

# ⚡ How it works

<p align="center">
  <strong>01 · Describe</strong>
  <br />
  Tell Leanux what you want to accomplish.
  <br /><br />
  <strong>02 · Generate</strong>
  <br />
  Get a command matching your intent.
  <br /><br />
  <strong>03 · Copy</strong>
  <br />
  Copy it and run it yourself in your terminal.
</p>

# ✨ Features

| Feature | Description |
|---|---|
| Natural language input | Describe tasks without memorizing syntax |
| Linux command generation | From everyday commands to specialized utilities |
| Copy-to-clipboard | Get your command without unnecessary steps |
| Focused interface | No chat history or conversational clutter |
| AI-assisted translation | Understands different phrasings and technical terminology |
| User-controlled execution | You decide what gets executed |

# 💡 What can you ask?

**Find all files larger than 500 MB.**

```bash
find . -type f -size +500M
```

**Show me the last 20 lines of a log file.**

```bash
tail -n 20 application.log
```

**Find which process is using port 3001.**

```bash
sudo fuser -v 3001/tcp
```

These are illustrative examples of the intended workflow.

# 🔒 Safety by design

Leanux is a command generator. Not a terminal agent.

**Leanux does not execute commands.**

- No automatic shell execution.
- No background scripts.
- No filesystem inspection.
- No autonomous system modifications.
- No hidden terminal operations.

Generated commands are displayed for you to inspect and copy.

You remain in control of your system at all times.

# 🧠 Why AI?

Natural language is not a fixed command syntax.

The same task can be described in many different ways. Static command lists and keyword matching cannot reliably understand every variation.

AI provides the flexibility to interpret intent and translate it into the appropriate shell syntax.

The model is the engine behind the translation. The product remains deliberately simple.

# 🎯 The philosophy

One purpose. One result. No unnecessary conversation.

Leanux is designed to reduce the time between knowing what you want to do and having the command to do it.

The terminal stays where it belongs: in your hands.

---

<p align="center">
  <sub>Built for Linux users who would rather get things done than memorize every command-line flag.</sub>
  <br />
  <strong>🐧 Leanux</strong>
</p>

## 🔧 Technical Documentation

Implementation details, command-validation boundaries, Bash integration,
recovery behavior, known limitations and reproducible security tests:

- [Technical and Security Documentation (German)](docs/TECHNICAL-SECURITY.md)
