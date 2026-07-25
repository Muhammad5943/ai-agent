import os
import sys
import json
import argparse
from dotenv import load_dotenv

# Import the core modules and tools from our refactored codebase
from core import CodingAgent, OllamaProvider, OpenAIProvider
from core.config import OLLAMA_BASE_URL, DEFAULT_WORKSPACE
from core.bilingual_support import detect_language, get_system_prompt_bilingual, get_help_message
from tools import get_default_registry

# Rich library imports for premium styling
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.status import Status

# Load env variables:
# 1. From current project directory (CWD)
load_dotenv()
# 2. From the AI-Agent application directory as fallback (for global API keys)
script_dir = os.path.dirname(os.path.abspath(__file__))
env_path = os.path.join(script_dir, ".env")
if os.path.exists(env_path):
    load_dotenv(env_path)

console = Console()

def parse_args():
    parser = argparse.ArgumentParser(description="AJ-Bot AI Agent CLI Interface", add_help=False)
    parser.add_argument("prompt", nargs="?", default=None, help="One-shot prompt to execute. If empty, starts interactive session.")
    parser.add_argument("-w", "--workspace", default=".", help="Workspace path (default: current directory)")
    parser.add_argument("-p", "--provider", choices=["ollama", "openrouter", "nvidia"], default="ollama", help="LLM Provider (default: ollama)")
    parser.add_argument("-m", "--model", default=None, help="Model name (default: qwen2.5-coder:14b-instruct for ollama)")
    parser.add_argument("-t", "--temperature", type=float, default=0.2, help="Temperature (default: 0.2)")
    parser.add_argument("--max-tokens", type=int, default=2048, help="Max Output Tokens (default: 2048)")
    parser.add_argument("-l", "--lang", choices=["id", "en", "auto"], default="auto", help="Language (id/en/auto, default: auto-detect)")
    parser.add_argument("-h", "--help", action="store_true", help="Show this help message")
    return parser.parse_args()

def main():
    args = parse_args()
    
    # Handle help flag with bilingual support
    if args.help:
        # Detect language from environment or default to Indonesian
        lang = args.lang if args.lang != "auto" else "id"
        help_text = get_help_message(lang)
        console.print(help_text)
        sys.exit(0)
    
    # 1. Resolve workspace path
    workspace_path = os.path.abspath(args.workspace)
    if not os.path.exists(workspace_path):
        console.print(f"[red]Error: Workspace path '{workspace_path}' does not exist.[/red]")
        sys.exit(1)
        
    # 2. Resolve LLM Provider & default models
    provider_name = args.provider
    model_name = args.model
    
    if provider_name == "ollama":
        llm_provider = OllamaProvider(OLLAMA_BASE_URL)
        if not model_name:
            model_name = "qwen2.5-coder:14b-instruct"
    elif provider_name == "openrouter":
        api_key = os.getenv("OPENROUTER_API_KEY")
        if not api_key:
            console.print("[red]Error: OPENROUTER_API_KEY environment variable not set.[/red]")
            sys.exit(1)
        llm_provider = OpenAIProvider(base_url="https://openrouter.ai/api/v1", api_key=api_key, provider_name="OpenRouter")
        if not model_name:
            model_name = "qwen/qwen-2.5-coder-32b-instruct"
    elif provider_name == "nvidia":
        api_key = os.getenv("NVIDIA_API_KEY")
        if not api_key:
            console.print("[red]Error: NVIDIA_API_KEY environment variable not set.[/red]")
            sys.exit(1)
        llm_provider = OpenAIProvider(base_url="https://integrate.api.nvidia.com/v1", api_key=api_key, provider_name="NVIDIA NIM")
        if not model_name:
            model_name = "nvidia/llama-3.1-nemotron-70b-instruct"
            
    # 3. Setup Agent
    tool_registry = get_default_registry()
    agent = CodingAgent(provider=llm_provider, tool_registry=tool_registry)
    
    # Callbacks implementation for streaming outputs
    current_stream = {"text": ""}
    active_status = [None]
    
    def on_chunk(delta):
        # Stop any active thinking/status loader when first text chunk arrives
        if active_status[0]:
            active_status[0].stop()
            active_status[0] = None
        current_stream["text"] += delta
        sys.stdout.write(delta)
        sys.stdout.flush()
        
    def on_tool_start(name, tool_args):
        # Newline if we were streaming text
        if current_stream["text"]:
            print()
            current_stream["text"] = ""
        
        # Stop thinking status
        if active_status[0]:
            active_status[0].stop()
        
        # Start tool running console loader
        active_status[0] = Status(f"[bold yellow]🔧 Menjalankan {name}...[/bold yellow]", console=console)
        active_status[0].start()
        console.print(f"[dim]Args: {json.dumps(tool_args)}[/dim]")
        
    def on_tool_end(name, result):
        if active_status[0]:
            active_status[0].stop()
            active_status[0] = None
        console.print(f"[bold green]✅ Selesai {name}[/bold green]")
        
        # Show a snippet of the result to keep terminal clean but informative
        snippet = str(result)
        if len(snippet) > 500:
            snippet = snippet[:500] + "\n... (output truncated, see file or code for full details)"
        console.print(Panel(snippet, title=f"Output {name}", border_style="dim"))
        
        # Restart the thinking status spinner as the model processes tool results next
        active_status[0] = Status("[bold yellow]🤖 Thinking...[/bold yellow]", console=console)
        active_status[0].start()
        
    messages = []
    
    # 4. Run either in One-Shot or Interactive mode
    if args.prompt:
        # One-Shot Command Execution
        prompt_text = args.prompt
        messages.append({"role": "user", "content": prompt_text})
        console.print(Panel(prompt_text, title="User Prompt", border_style="blue"))
        
        try:
            active_status[0] = Status("[bold yellow]🤖 Thinking...[/bold yellow]", console=console)
            active_status[0].start()
            agent.run(
                messages=messages,
                model=model_name,
                workspace_path=workspace_path,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                on_chunk=on_chunk,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end
            )
            print() # newline
        except KeyboardInterrupt:
            console.print("\n[yellow]Proses dibatalkan oleh pengguna.[/yellow]")
        except Exception as e:
            console.print(f"\n[red]Error: {str(e)}[/red]")
        finally:
            if active_status[0]:
                active_status[0].stop()
                active_status[0] = None
    else:
        # Interactive Session Loop
        console.print(Panel(
            f"Workspace : [bold green]{workspace_path}[/bold green]\n"
            f"Provider  : [bold]{provider_name}[/bold]\n"
            f"Model     : [bold cyan]{model_name}[/bold cyan]\n"
            f"Language  : [bold]Auto-detect (Indonesian/English)[/bold]\n"
            f"Ketik [bold red]exit[/bold red] atau [bold red]quit[/bold red] untuk keluar.\n"
            f"Ketik [bold red]--help[/bold red] untuk bantuan.",
            title="🤖 AJ-Bot Agent CLI",
            border_style="green"
        ))
        
        while True:
            try:
                user_input = Prompt.ask("\n[bold blue]You[/bold blue]")
                
                if user_input.strip().lower() in ["--help", "-h", "help", "bantuan"]:
                    detected_lang = detect_language(user_input)
                    help_text = get_help_message(detected_lang)
                    console.print(help_text)
                    continue
                
                if user_input.strip().lower() in ["exit", "quit", "keluar"]:
                    console.print("[yellow]Sampai jumpa![/yellow]")
                    break
                if not user_input.strip():
                    continue
                    
                messages.append({"role": "user", "content": user_input})
                console.print("\n[bold magenta]Agent[/bold magenta]: ", end="")
                current_stream["text"] = ""
                
                active_status[0] = Status("[bold yellow]🤖 Thinking...[/bold yellow]", console=console)
                active_status[0].start()
                new_messages = agent.run(
                    messages=messages,
                    model=model_name,
                    workspace_path=workspace_path,
                    temperature=args.temperature,
                    max_tokens=args.max_tokens,
                    on_chunk=on_chunk,
                    on_tool_start=on_tool_start,
                    on_tool_end=on_tool_end
                )
                print() # newline
                messages.extend(new_messages)
                
            except KeyboardInterrupt:
                console.print("\n[yellow]Interrupted. Kembali ke chat...[/yellow]")
                continue
            except Exception as e:
                console.print(f"\n[red]Error: {str(e)}[/red]")
            finally:
                if active_status[0]:
                    active_status[0].stop()
                    active_status[0] = None
                
if __name__ == "__main__":
    main()
