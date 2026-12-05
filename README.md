# Orion AI Assistant

👉 **[Website (Installation)](https://orion-ai-assistant.github.io/orion-ai-assistant/)**

Orion AI Assistant is a unified, cross-platform ecosystem designed to orchestrate local and cloud-based AI models seamlessly. It provides an intuitive installer and a modular architecture to handle LLMs, Embeddings, TTS (Text-To-Speech), and Vision models through a single, easy-to-use interface.

## 🚀 Features
- **Cross-Platform Support**: Run on Windows, macOS, or Linux.
- **Dual Installation Modes**: Choose between a lightweight, native (Local) setup or an isolated (Docker) deployment.
- **Automated Dependency Management**: Automatically provisions PostgreSQL and Redis via portable binaries (Windows) or native package managers (Homebrew/APT).
- **Interactive UI Installer**: A slick web-based installation wizard to configure models, API keys, and hardware acceleration directly from your browser.
- **Orion Router Integration**: Dynamically routes requests across multiple providers (OpenAI, Gemini, Local Llama.cpp) with load balancing and intelligent failover.

## 📦 Architecture
- **Orion Hub (API & Worker)**: The central brain managing tasks, configuration, and background processing.
- **Orion Router**: The high-performance API gateway handling rate limits, model fallback, and request proxying.
- **Services Ecosystem**: Modular integrations for external AI models, including `llama-cpp`, `orion-tts`, and more.

## ⚙️ Getting Started

### Install (Windows)
Paste this into **cmd** or **PowerShell** (the same line works in both):

```powershell
powershell -c "iex(irm raw.github.com/orion-ai-assistant/orion-ai-assistant/main/get-orion.ps1)"
```

It downloads the signed installer package from this project's GitHub release feed, verifies it and opens the
**Orion kurulumu** window: pick the folder and the type (Orion center, or only the window that connects to another
PC's Orion), press **Kur**. Orion opens when it is done; updates arrive on their own. Already installed? The same
command adds whatever is missing and leaves the rest untouched. macOS / Linux: coming soon.

### Development (from source)
Prerequisites: **Git**, **Python 3.10+** (local mode), **Docker & Docker Compose** (Docker mode).

```bash
git clone https://github.com/orion-ai-assistant/orion-ai-assistant.git
cd orion-ai-assistant
python manager.py installer local     # or: python manager.py installer docker
```

### CLI Commands
Orion provides a unified CLI tool (`manager.py`) to manage your environment:

- `python manager.py setup [local|docker]` : Prepares the databases, virtual environments, and fetches the Router without launching the GUI.
- `python manager.py start [local|docker]` : Starts all configured services.
- `python manager.py stop [local|docker]` : Stops all background processes and containers.

## 📚 Documentation
For more detailed documentation, API references, and architecture overviews, please refer to our internal wiki or the `docs/` folder (coming soon).

## 🤝 Contributing
Contributions are welcome! Feel free to open issues or submit pull requests.

## 📄 License
MIT License