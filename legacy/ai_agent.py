import sys
from ollama_client import chat
from rich.console import Console
from rich.markdown import Markdown
from rich.live import Live

console = Console()

SYSTEM_PROMPT = """Kamu adalah AI Agent spesialis coding bernama QwenCoder.
Tugasmu adalah:
1. Menulis kode yang bersih, efisien, dan terdokumentasi dengan baik.
2. Melakukan reasoning mendalam sebelum memberikan solusi.
3. Menjelaskan kode dengan bahasa yang mudah dipahami.
4. Mendeteksi dan memperbaiki bug.

Gunakan bahasa Indonesia untuk penjelasan, namun kode tetap dalam bahasa Inggris.
Berikan reasoning langkah demi langkah jika tugasnya kompleks.
"""

class QwenAgent:
    def __init__(self, model: str = "qwen2.5-coder:7b"):
        self.model = model
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
    
    def chat_interactive(self, user_input: str):
        self.history.append({"role": "user", "content": user_input})
        
        full_response = ""
        console.print(f"\n[bold blue]🤖 QwenCoder ({self.model}):[/bold blue]")
        
        with Live("", console=console, refresh_per_second=10) as live:
            for chunk in chat(self.history, model=self.model):
                full_response += chunk
                live.update(Markdown(full_response))
        
        self.history.append({"role": "assistant", "content": full_response})
        return full_response

    def reset(self):
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        console.print("[green]✓ Histori percakapan telah direset.[/green]")

def main():
    agent = QwenAgent()
    console.print("[bold cyan]========================================[/bold cyan]")
    console.print("[bold white]   QwenCoder 32B Local AI Agent   [/bold white]")
    console.print("[bold cyan]========================================[/bold cyan]")
    console.print("Ketik [bold yellow]'exit'[/bold yellow] untuk keluar, [bold yellow]'/reset'[/bold yellow] untuk hapus histori.")
    
    while True:
        try:
            user_input = console.input("\n[bold green]💬 Anda:[/bold green] ").strip()
            
            if not user_input:
                continue
            if user_input.lower() in ["exit", "quit"]:
                console.print("[italic]Sampai jumpa![/italic]")
                break
            if user_input == "/reset":
                agent.reset()
                continue
            
            agent.chat_interactive(user_input)
            
        except KeyboardInterrupt:
            console.print("\n[italic]Sesi dihentikan.[/italic]")
            break

if __name__ == "__main__":
    main()
