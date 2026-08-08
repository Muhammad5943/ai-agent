import * as vscode;

export function activate(context: vscode.ExtensionContext) {
    const provider = new AJBotChatProvider(context.extensionUri);
    context.subscriptions.push(
        vscode.workspace.registerWebviewViewProvider('aj-bot-chat-view', provider)
    );
}

class AJBotChatProvider implements vscode.WebviewViewProvider {
    private _webview?: vscode.Webview;

    constructor(private readonly context_uri: vscode.Uri) {}

    public resolveWebview(webview: vscode.Webview) {
        this._webview = webview;
        webview.options = {
            enableScripts: true,
            retainContextWindow: true,
            name: 'AJ_Bot_Chat'
        };

        webview.html = `
            <html style="background-color: #1e1e1e; color: white; font-family: sans-serif;">
            <body style="padding: 10px;">
                <div id="chat" style="height: 85%; overflow-y: auto; margin-bottom: 10px; padding: 10px; border: 1px solid #3c3c3c; border-radius: 4px;">
                    Welcome to AJ-Bot. How can I help you with your code?
                </div>
                <input type="text" id="input" style="width: 100%; background: #3c3c3c; color: white; border: 1px solid #555; padding: 8px; border-radius: 4px;" placeholder="Type your command..." />
                <script>
                    const input = document.getElementById('input');
                    const chat = document.getElementById('chat');

                    input.addEventListener('keypress', async (e) => {
                        if(e.key === 'Enter') {
                            const val = input.value;
                            chat.innerHTML += '<p><b style="color: #007acc;">You:</b> ' + val + '</p>';
                            input.value = '';

                            try {
                                const response = await fetch('http://localhost:8000', {
                                    method: 'POST',
                                    body: JSON.stringify({ message: val }),
                                    headers: { 'Content-Type': 'application/json' }
                                });
                                const data = await response.json();
                                chat.innerHTML += '<p><b style="color: #007acc;">AJ-Bot:</b> ' + data.reply + '</p>';
                            } catch (err) {
                                chat.innerHTML += '<p style="color: red;">Error: Bridge not found at localhost:8000</p>';
                            }
                        }
                    });
                </script>
            </body>
            </html>
        `;
    }
}
