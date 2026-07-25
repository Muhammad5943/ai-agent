# terminal_execution.py - Skill untuk menjalankan terminal commands

import subprocess
import os
import json
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime
import threading
import time


class TerminalExecutionSkill:
    """Skill untuk menjalankan command di terminal dengan safety checks"""
    
    # Commands yang dilarang karena security/safety
    BLOCKED_COMMANDS = {
        'rm', 'rmdir', 'mkfs', 'fdisk', 'dd',  # Destructive
        'passwd', 'sudo', 'su',                 # Privilege escalation
        'reboot', 'shutdown', 'halt',           # System commands
        'kill -9', 'pkill -9',                  # Force kill
    }
    
    def __init__(self, workspace_path: str = ".", timeout: int = 30):
        self.workspace = Path(workspace_path).resolve()
        self.timeout = timeout
        self.execution_log = []
        self.max_output_size = 10000  # chars
    
    def _is_safe_command(self, command: str) -> Tuple[bool, str]:
        """Check if command is safe to execute"""
        cmd_lower = command.lower().strip()
        
        # Check for blocked commands
        for blocked in self.BLOCKED_COMMANDS:
            if blocked in cmd_lower:
                return False, f"Command blocked for safety: {blocked}"
        
        # Allow common safe commands
        safe_prefixes = ['python', 'node', 'npm', 'pip', 'git', 'ls', 'pwd', 
                        'echo', 'cat', 'grep', 'find', 'curl', 'wget', 'tar',
                        'mkdir', 'cp', 'mv', 'touch', 'chmod', 'cd', 'bash',
                        'sh', 'make', 'gcc', 'java', 'ruby', 'go', 'cargo']
        
        if any(cmd_lower.startswith(prefix) for prefix in safe_prefixes):
            return True, "Safe command"
        
        # Block everything else by default
        return False, "Command not in whitelist"
    
    def execute_command(self, 
                       command: str, 
                       shell: bool = True,
                       capture_output: bool = True,
                       timeout: int = None) -> Dict[str, Any]:
        """
        Execute terminal command safely
        
        Args:
            command: Command to execute
            shell: Run through shell
            capture_output: Capture stdout/stderr
            timeout: Command timeout in seconds
        
        Returns:
            Execution result with output & status
        """
        
        # Safety check
        is_safe, reason = self._is_safe_command(command)
        if not is_safe:
            return {
                "success": False,
                "error": reason,
                "command": command,
                "blocked": True
            }
        
        timeout = timeout or self.timeout
        
        try:
            start_time = time.time()
            
            # Execute command
            process = subprocess.Popen(
                command,
                shell=shell,
                stdout=subprocess.PIPE if capture_output else None,
                stderr=subprocess.PIPE if capture_output else None,
                cwd=str(self.workspace),
                text=True
            )
            
            # Wait for completion with timeout
            stdout, stderr = process.communicate(timeout=timeout)
            duration = time.time() - start_time
            
            # Truncate large outputs
            if stdout and len(stdout) > self.max_output_size:
                truncated_out = True
                stdout = stdout[:self.max_output_size] + f"\n... (truncated, {len(stdout)} total chars)"
            else:
                truncated_out = False
            
            if stderr and len(stderr) > self.max_output_size:
                truncated_err = True
                stderr = stderr[:self.max_output_size] + f"\n... (truncated, {len(stderr)} total chars)"
            else:
                truncated_err = False
            
            result = {
                "success": True,
                "command": command,
                "return_code": process.returncode,
                "stdout": stdout or "",
                "stderr": stderr or "",
                "duration_seconds": round(duration, 2),
                "truncated_stdout": truncated_out,
                "truncated_stderr": truncated_err,
                "execution_time": datetime.now().isoformat()
            }
            
            # Log execution
            self.execution_log.append({
                "command": command,
                "timestamp": datetime.now().isoformat(),
                "success": process.returncode == 0,
                "duration": round(duration, 2)
            })
            
            return result
        
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": f"Command timeout (>{timeout}s)",
                "command": command,
                "timeout": True
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "command": command
            }
    
    def run_script(self, script_path: str, language: str = None) -> Dict[str, Any]:
        """
        Run script file
        
        Args:
            script_path: Path to script
            language: Override language detection
        
        Returns:
            Execution result
        """
        try:
            target = (self.workspace / script_path).resolve()
            
            if not target.exists():
                return {
                    "success": False,
                    "error": f"Script not found: {script_path}"
                }
            
            # Detect language
            if language:
                lang = language.lower()
            else:
                ext = target.suffix.lower()
                ext_map = {
                    '.py': 'python',
                    '.js': 'node',
                    '.sh': 'bash',
                    '.rb': 'ruby',
                    '.go': 'go',
                    '.java': 'java',
                    '.rs': 'cargo run'
                }
                lang = ext_map.get(ext, None)
            
            if not lang:
                return {
                    "success": False,
                    "error": f"Unknown script language: {target.suffix}"
                }
            
            # Build command
            if lang == 'python':
                cmd = f"python3 {script_path}"
            elif lang == 'node':
                cmd = f"node {script_path}"
            elif lang == 'bash':
                cmd = f"bash {script_path}"
            elif lang == 'ruby':
                cmd = f"ruby {script_path}"
            elif lang == 'go':
                cmd = f"go run {script_path}"
            elif lang == 'java':
                cmd = f"java {script_path}"
            elif lang == 'cargo run':
                cmd = f"cargo run {script_path}"
            else:
                return {
                    "success": False,
                    "error": f"Unsupported language: {lang}"
                }
            
            # Execute
            return self.execute_command(cmd)
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    def test_command(self, command: str) -> Dict[str, Any]:
        """
        Test if command is safe without executing
        
        Args:
            command: Command to test
        
        Returns:
            Safety check result
        """
        is_safe, reason = self._is_safe_command(command)
        
        return {
            "command": command,
            "is_safe": is_safe,
            "reason": reason,
            "blocked": not is_safe
        }
    
    def get_execution_log(self) -> List[Dict]:
        """Get log of all command executions"""
        return self.execution_log
    
    def get_environment_info(self) -> Dict[str, Any]:
        """Get environment information"""
        try:
            # Get Python info
            python_version = subprocess.check_output(
                ["python3", "--version"],
                text=True
            ).strip()
            
            # Get Node info (if available)
            try:
                node_version = subprocess.check_output(
                    ["node", "--version"],
                    text=True
                ).strip()
            except:
                node_version = "Not installed"
            
            # Get Git info (if available)
            try:
                git_version = subprocess.check_output(
                    ["git", "--version"],
                    text=True
                ).strip()
            except:
                git_version = "Not installed"
            
            return {
                "success": True,
                "workspace": str(self.workspace),
                "python": python_version,
                "node": node_version,
                "git": git_version,
                "os": os.name,
                "platform": os.uname().sysname if hasattr(os, 'uname') else "unknown"
            }
        
        except Exception as e:
            return {
                "success": False,
                "error": str(e)
            }
    
    def install_package(self, package: str, manager: str = "pip") -> Dict[str, Any]:
        """
        Install package using package manager
        
        Args:
            package: Package name
            manager: Package manager (pip, npm, etc)
        
        Returns:
            Installation result
        """
        commands = {
            "pip": f"pip install {package}",
            "pip3": f"pip3 install {package}",
            "npm": f"npm install {package}",
            "yarn": f"yarn add {package}",
            "apt": f"sudo apt-get install {package}",  # Will be blocked
        }
        
        if manager not in commands:
            return {
                "success": False,
                "error": f"Unknown package manager: {manager}"
            }
        
        cmd = commands[manager]
        result = self.execute_command(cmd)
        
        return {
            **result,
            "package": package,
            "manager": manager
        }


# Advanced terminal operations
class AdvancedTerminalSkill:
    """Advanced terminal operations like piping, conditional execution"""
    
    def __init__(self, terminal_skill: TerminalExecutionSkill):
        self.terminal = terminal_skill
    
    def run_pipeline(self, commands: List[str]) -> Dict[str, Any]:
        """
        Run pipeline of commands (chain with |)
        
        Args:
            commands: List of commands to pipe
        
        Returns:
            Pipeline result
        """
        if not commands:
            return {
                "success": False,
                "error": "No commands provided"
            }
        
        # Combine commands with pipe
        pipeline = " | ".join(commands)
        
        return self.terminal.execute_command(pipeline)
    
    def run_conditional(self, 
                       if_command: str, 
                       then_command: str,
                       else_command: str = None) -> Dict[str, Any]:
        """
        Run conditional command execution
        
        Args:
            if_command: Condition command
            then_command: Execute if condition succeeds
            else_command: Execute if condition fails
        
        Returns:
            Execution result
        """
        full_command = f"{if_command} && {then_command}"
        if else_command:
            full_command += f" || {else_command}"
        
        return self.terminal.execute_command(full_command)
    
    def run_parallel(self, commands: List[str], max_workers: int = 4) -> Dict[str, Any]:
        """
        Run commands in parallel
        
        Args:
            commands: List of commands
            max_workers: Max concurrent executions
        
        Returns:
            Results from all commands
        """
        import concurrent.futures
        
        results = {}
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {}
            for i, cmd in enumerate(commands):
                future = executor.submit(self.terminal.execute_command, cmd)
                futures[i] = future
            
            for i, future in futures.items():
                try:
                    results[i] = future.result(timeout=self.terminal.timeout)
                except Exception as e:
                    results[i] = {
                        "success": False,
                        "error": str(e),
                        "command_index": i
                    }
        
        return {
            "success": True,
            "total_commands": len(commands),
            "results": results,
            "execution_time": datetime.now().isoformat()
        }


# Register skills with agent
def register_terminal_execution_skill(registry) -> TerminalExecutionSkill:
    """Register terminal execution skill with tool registry"""
    
    skill = TerminalExecutionSkill()
    advanced = AdvancedTerminalSkill(skill)
    
    # Basic execution
    registry.register(
        name="execute_command",
        func=skill.execute_command,
        description="Execute terminal command safely",
        required=["command"],
        optional=["shell", "capture_output", "timeout"]
    )
    
    registry.register(
        name="run_script",
        func=skill.run_script,
        description="Run script file (py, js, sh, rb, go, java)",
        required=["script_path"],
        optional=["language"]
    )
    
    registry.register(
        name="test_command",
        func=skill.test_command,
        description="Test if command is safe without executing",
        required=["command"]
    )
    
    # Environment
    registry.register(
        name="get_environment_info",
        func=skill.get_environment_info,
        description="Get environment info (Python, Node, Git versions)",
        required=[]
    )
    
    registry.register(
        name="install_package",
        func=skill.install_package,
        description="Install package using package manager",
        required=["package"],
        optional=["manager"]
    )
    
    # Advanced operations
    registry.register(
        name="run_pipeline",
        func=advanced.run_pipeline,
        description="Run pipeline of commands (chain with |)",
        required=["commands"]
    )
    
    registry.register(
        name="run_conditional",
        func=advanced.run_conditional,
        description="Run conditional command execution (if/then/else)",
        required=["if_command", "then_command"],
        optional=["else_command"]
    )
    
    registry.register(
        name="run_parallel",
        func=advanced.run_parallel,
        description="Run commands in parallel",
        required=["commands"],
        optional=["max_workers"]
    )
    
    return skill
