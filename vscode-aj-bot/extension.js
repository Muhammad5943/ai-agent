const vscode = require('vscode');
const cp = require('child_process');

function activate(context) {
  let disposable = vscode.commands.registerCommand('aj-bot.run', async function () {
    let editor = vscode.window.activeTextEditor;
    if (!editor) {
      const doc = await vscode.workspace.openTextDocument({ content: '' });
      editor = await vscode.window.showTextDocument(doc);
    }

    // If the user has selected text, use it as the initial input. Otherwise ask for input.
    const selection = editor.document.getText(editor.selection).trim();
    const initialInput = selection || await vscode.window.showInputBox({ prompt: 'Prompt untuk pipeline aj-bot (biarkan kosong untuk default)' });

    // Ask for pipeline: comma-separated providers or preset
    const pipelineChoice = await vscode.window.showInputBox({ prompt: 'Pipeline providers (comma-separated), e.g. chatgpt,claude,ollama or use "preset:assistant"', value: 'chatgpt' });
    if (pipelineChoice === undefined) return; // user cancelled

    const providers = pipelineChoice.startsWith('preset:')
      ? expandPreset(pipelineChoice.substring(7))
      : pipelineChoice.split(',').map(s => s.trim()).filter(Boolean);

    if (providers.length === 0) {
      vscode.window.showErrorMessage('Pipeline kosong — batalkan');
      return;
    }

    vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'Running aj-bot pipeline...', cancellable: false }, async (progress) => {
      try {
        let input = initialInput || '';
        for (let i = 0; i < providers.length; i++) {
          const p = providers[i].toLowerCase();
          progress.report({ message: `Step ${i+1}: ${p}` });
          const providerCmd = providerCommand(p, input);
          if (!providerCmd) {
            vscode.window.showErrorMessage(`Unknown provider: ${p}`);
            return;
          }

          const stdout = await execCommand(providerCmd.command, providerCmd.args);
          input = stdout.trim();
          if (!input) {
            vscode.window.showWarningMessage(`Provider ${p} returned empty output at step ${i+1}`);
            break;
          }
        }

        if (input) {
          await editor.edit(editBuilder => {
            const pos = editor.selection.active;
            editBuilder.insert(pos, input);
          });
          vscode.window.showInformationMessage('Pipeline output inserted');
        } else {
          vscode.window.showInformationMessage('Pipeline completed with no output');
        }
      } catch (e) {
        const message = e instanceof Error ? e.message : String(e);
        vscode.window.showErrorMessage(`aj-bot failed: ${message}`);
      }
    });

    // Helpers
    function expandPreset(name) {
      if (name === 'assistant') return ['chatgpt','claude'];
      return ['chatgpt'];
    }

    function providerCommand(provider, input) {
      // These are example command builders. Adjust to your local CLI tools.
      const map = {
        'chatgpt': { command: 'aj-bot', args: ['--provider', 'chatgpt', '--prompt', input] },
        'claude': { command: 'aj-bot', args: ['--provider', 'claude', '--prompt', input] },
        'ollama': { command: 'ollama', args: ['run', 'gpt-4o', '--prompt', input] },
        'gemini': { command: 'aj-bot', args: ['--provider', 'gemini', '--prompt', input] },
        'local': { command: 'aj-bot', args: ['--prompt', input] }
      };
      return map[provider];
    }

    function execCommand(command, args) {
      return new Promise((resolve, reject) => {
        cp.execFile(command, args, { maxBuffer: 50 * 1024 * 1024 }, (err, stdout, stderr) => {
          if (err) {
            const message = stderr?.trim() || err.message;
            return reject(new Error(message));
          }
          resolve(stdout || '');
        });
      });
    }

  });

  context.subscriptions.push(disposable);
}

function deactivate() {}

module.exports = { activate, deactivate };
