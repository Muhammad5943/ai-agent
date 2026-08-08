aj-bot CLI Integration for VS Code

Usage
1. Ensure `aj-bot` CLI is installed and available in PATH.
2. In VS Code, open this workspace and press F5 to run the Extension Development Host.
3. In the new Extension Development Host window, open a file and place the cursor where you want output.
4. Run the command: Command Palette → "aj-bot: Run". Enter a prompt (optional). The extension will run `aj-bot` and insert stdout at the cursor.

Notes
- If aj-bot expects input via stdin instead of CLI args, extension.js can be adjusted to write to child.stdin.
- To package as a VSIX for installation, use `vsce package` (install vsce first).

Pipeline support
- The extension supports simple pipelines: when running the command, enter providers as comma-separated values (e.g. `chatgpt,claude,ollama`). The output of each step is piped as the prompt to the next.
- Default provider templates assume commands like `aj-bot --provider NAME --prompt "{input}"` or `ollama run MODEL --prompt "{input}"`.
- To customize provider command templates, edit `extension.js` function providerCommandTemplate.
- Ensure provider CLIs (aj-bot, ollama, etc.) are installed and available in PATH in the VS Code environment (restart VS Code if necessary).
