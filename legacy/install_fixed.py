# Fixed install script with bug corrections
import os

BASE = "/home/muhammad/apps/ai-agent"
os.makedirs(BASE, exist_ok=True)

# Create __init__.py
with open(os.path.join(BASE, "__init__.py"), "w") as f:
    f.write("# AI Agent Package\n")
print("Created __init__.py")

# Fixed agent_core.py
ac = """# agent_core.py - Deep Learning, Reasoning & Planning
import os
import json
import hashlib
import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Any

@dataclass
class Thought:
    id: str
    content: str
    type: str
    confidence: float
    timestamp: datetime = field(default_factory=datetime.now)

@dataclass
class Plan:
    id: str
    goal: str
    steps: List[Dict]
    current_step: int = 0
    status: str = 'pending'
    created_at: datetime = field(default_factory=datetime.now)
    completed_at: Optional[datetime] = None

class DeepLearner:
    def __init__(self, memory_path=".memory"):
        self.memory_path = memory_path
        self.patterns: Dict = {}
        self.knowledge: Dict = {}
        self.experiences: List = []
        os.makedirs(memory_path, exist_ok=True)
        self._load()
    
    def _load(self):
        try:
            p_file = os.path.join(self.memory_path, "patterns.json")
            k_file = os.path.join(self.memory_path, "knowledge.json")
            e_file = os.path.join(self.memory_path, "experiences.json")
            if os.path.exists(p_file):
                with open(p_file, 'r', encoding='utf-8') as f:
                    self.patterns = json.load(f)
            if os.path.exists(k_file):
                with open(k_file, 'r', encoding='utf-8') as f:
                    self.knowledge = json.load(f)
            if os.path.exists(e_file):
                with open(e_file, 'r', encoding='utf-8') as f:
                    self.experiences = json.load(f)
        except Exception as e:
            print(f"Warning: Could not load memory: {e}")
    
    def _save(self):
        try:
            with open(os.path.join(self.memory_path, "patterns.json"), 'w', encoding='utf-8') as f:
                json.dump(self.patterns, f, indent=2)
            with open(os.path.join(self.memory_path, "knowledge.json"), 'w', encoding='utf-8') as f:
                json.dump(self.knowledge, f, indent=2)
            with open(os.path.join(self.memory_path, "experiences.json"), 'w', encoding='utf-8') as f:
                json.dump(self.experiences, f, indent=2, default=str)
        except Exception as e:
            print(f"Warning: Could not save memory: {e}")
    
    def learn(self, input_pattern: str, output_pattern: str, context: Dict = None) -> Dict:
        if not input_pattern or not output_pattern:
            return {"status": "error", "message": "Empty pattern"}
        key = hashlib.md5(input_pattern.encode()).hexdigest()[:12]
        self.patterns[key] = {
            "input": input_pattern,
            "output": output_pattern,
            "context": context or {},
            "frequency": self.patterns.get(key, {}).get("frequency", 0) + 1,
            "last_updated": datetime.now().isoformat()
        }
        self._save()
        return {"status": "learned", "total_patterns": len(self.patterns), "key": key}
    
    def predict(self, input_data: str) -> Dict:
        if not input_data:
            return {"prediction": None, "confidence": 0}
        best_match = None
        best_score = 0
        words = set(input_data.lower().split())
        if not words:
            return {"prediction": None, "confidence": 0}
        for key, p in self.patterns.items():
            pattern_words = set(p["input"].lower().split())
            score = len(words & pattern_words)
            if score > best_score:
                best_score = score
                best_match = p
        if best_match and best_score > 0:
            return {
                "prediction": best_match["output"],
                "confidence": min(best_score / len(words), 1.0),
                "matched_input": best_match["input"],
                "frequency": best_match.get("frequency", 1)
            }
        return {"prediction": None, "confidence": 0}
    
    def update_knowledge(self, subject: str, predicate: str, object_: str, confidence: float = 1.0) -> Dict:
        if not subject or not predicate:
            return {"status": "error", "message": "Empty subject or predicate"}
        if subject not in self.knowledge:
            self.knowledge[subject] = {}
        self.knowledge[subject][predicate] = {
            "object": object_,
            "confidence": confidence,
            "updated_at": datetime.now().isoformat()
        }
        self._save()
        return {"status": "knowledge_updated"}
    
    def query_knowledge(self, subject: str, predicate: str = None):
        if subject in self.knowledge:
            if predicate:
                return self.knowledge[subject].get(predicate)
            return self.knowledge[subject]
        return None
    
    def add_experience(self, situation: str, action: str, result: str, success: bool = True):
        self.experiences.append({
            "situation": situation,
            "action": action,
            "result": result,
            "success": success,
            "timestamp": datetime.now().isoformat()
        })
        # Keep only last 1000 experiences
        if len(self.experiences) > 1000:
            self.experiences = self.experiences[-1000:]
        self._save()

class ReasoningEngine:
    def __init__(self, learner: DeepLearner):
        self.learner = learner
        self.thought_chain: List[Thought] = []
    
    async def reason(self, query: str, context: Dict = None, reasoning_type: str = "hybrid") -> Dict:
        if not query:
            return {"conclusion": "Empty query", "confidence": 0, "thoughts": []}
        
        self.thought_chain = [
            Thought(id="1", content=f"Observing: {query[:100]}", type="observation", confidence=1.0),
        ]
        
        # Check for learned patterns
        prediction = self.learner.predict(query)
        
        if prediction and prediction.get("prediction"):
            self.thought_chain.append(
                Thought(id="2", content=f"Found pattern: {prediction['matched_input'][:50]}", 
                       type="pattern_match", confidence=prediction["confidence"])
            )
            conclusion = f"Based on learned patterns: {prediction['prediction']}"
            confidence = prediction["confidence"]
        else:
            self.thought_chain.append(
                Thought(id="2", content="No matching pattern found", type="inference", confidence=0.5)
            )
            conclusion = "No specific recommendation available from learned patterns"
            confidence = 0.5
        
        self.thought_chain.append(
            Thought(id="3", content="Forming conclusion", type="conclusion", confidence=confidence)
        )
        
        return {
            "conclusion": conclusion,
            "confidence": confidence,
            "thoughts": [{"id": t.id, "content": t.content, "type": t.type, "confidence": t.confidence} 
                        for t in self.thought_chain],
            "prediction": prediction
        }

class Planner:
    def __init__(self, reasoner: ReasoningEngine):
        self.reasoner = reasoner
        self.plans: Dict[str, Dict] = {}
    
    async def create_plan(self, goal: str, constraints: Dict = None) -> Any:
        if not goal:
            raise ValueError("Goal cannot be empty")
        
        plan_id = f"plan_{len(self.plans)}_{datetime.now().strftime('%H%M%S')}"
        
        # Analyze goal to create appropriate steps
        steps = []
        step_id = 0
        
        if any(kw in goal.lower() for kw in ["analyze", "research", "investigate", "understand"]):
            steps.append({"id": f"step_{step_id}", "action": "gather_info", "description": "Gather relevant information", "status": "pending", "dependencies": []})
            step_id += 1
            steps.append({"id": f"step_{step_id}", "action": "analyze", "description": "Analyze the information", "status": "pending", "dependencies": [f"step_{step_id-1}"]})
            step_id += 1
        
        if any(kw in goal.lower() for kw in ["create", "build", "develop", "write", "implement"]):
            deps = [s["id"] for s in steps] if steps else []
            steps.append({"id": f"step_{step_id}", "action": "design", "description": "Design the solution", "status": "pending", "dependencies": deps})
            step_id += 1
            steps.append({"id": f"step_{step_id}", "action": "implement", "description": "Implement the solution", "status": "pending", "dependencies": [f"step_{step_id-1}"]})
            step_id += 1
        
        # Always add verification step
        deps = [s["id"] for s in steps] if steps else []
        steps.append({"id": f"step_{step_id}", "action": "verify", "description": "Verify the results", "status": "pending", "dependencies": deps})
        
        plan_data = {
            "id": plan_id,
            "goal": goal,
            "steps": steps,
            "constraints": constraints or {},
            "created_at": datetime.now().isoformat(),
            "status": "pending"
        }
        
        self.plans[plan_id] = plan_data
        return type("Plan", (), plan_data)()
    
    async def execute_plan(self, plan_id: str, step_executor=None) -> Dict:
        plan = self.plans.get(plan_id)
        if not plan:
            return {"error": "Plan not found", "plan_id": plan_id}
        
        plan["status"] = "running"
        results = []
        failed_steps = []
        
        for step in plan["steps"]:
            step["status"] = "running"
            step["started_at"] = datetime.now().isoformat()
            
            try:
                if step_executor:
                    result = await step_executor(step)
                else:
                    # Default execution - just simulate
                    await asyncio.sleep(0.01)
                    result = {"status": "completed", "message": f"Executed {step['action']}"}
                
                step["status"] = "completed"
                step["completed_at"] = datetime.now().isoformat()
                step["result"] = result
                results.append({"step": step["id"], "result": result})
                
            except Exception as e:
                step["status"] = "failed"
                step["error"] = str(e)
                failed_steps.append({"step": step["id"], "error": str(e)})
        
        if failed_steps:
            plan["status"] = "failed"
            return {
                "status": "failed",
                "plan_id": plan_id,
                "failed_steps": failed_steps,
                "completed_steps": len(results)
            }
        
        plan["status"] = "completed"
        plan["completed_at"] = datetime.now().isoformat()
        
        return {
            "status": "completed",
            "plan_id": plan_id,
            "steps_completed": len(results),
            "results": results
        }
    
    def get_plan(self, plan_id: str) -> Optional[Dict]:
        return self.plans.get(plan_id)
    
    def list_plans(self) -> List[str]:
        return list(self.plans.keys())

def get_agent(memory_path: str = ".memory") -> Dict[str, Any]:
    learner = DeepLearner(memory_path)
    reasoner = ReasoningEngine(learner)
    planner = Planner(reasoner)
    return {"learner": learner, "reasoner": reasoner, "planner": planner}
"""

with open(os.path.join(BASE, "agent_core.py"), "w") as f:
    f.write(ac)
print("Created agent_core.py (fixed)")

# Fixed agentic_tools.py
at = """# agentic_tools.py - File Operations & Code Execution
import os
import asyncio
import tempfile
import shutil
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

class FileManager:
    def __init__(self, base_path: str = ".", safety_mode: bool = True):
        self.base_path = Path(base_path).resolve()
        self.safety_mode = safety_mode
        self.backups_dir = self.base_path / ".backups"
        try:
            self.backups_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            print(f"Warning: Could not create backups directory: {e}")
    
    def _resolve_path(self, path: str) -> Path:
        target = (self.base_path / path).resolve()
        if self.safety_mode:
            # Check if target is within base_path
            try:
                target.relative_to(self.base_path)
            except ValueError:
                raise ValueError(f"Access denied: '{path}' escapes base directory")
        return target
    
    def _create_backup(self, path: Path) -> Optional[str]:
        if not path.exists() or not path.is_file():
            return None
        try:
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            backup_name = f"{path.name}.{timestamp}.bak"
            backup_path = self.backups_dir / backup_name
            shutil.copy2(path, backup_path)
            return str(backup_path)
        except Exception as e:
            print(f"Warning: Could not create backup: {e}")
            return None
    
    def read(self, path: str, encoding: str = 'utf-8') -> Dict:
        try:
            target = self._resolve_path(path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {path}"}
            
            if target.is_dir():
                contents = []
                try:
                    for item in target.iterdir():
                        stat = item.stat()
                        contents.append({
                            "name": item.name,
                            "type": "directory" if item.is_dir() else "file",
                            "size": stat.st_size if item.is_file() else None,
                            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat()
                        })
                except PermissionError:
                    return {"success": False, "error": f"Permission denied: {path}"}
                
                return {
                    "success": True,
                    "type": "directory",
                    "path": str(path),
                    "contents": contents
                }
            
            # It's a file
            try:
                content = target.read_text(encoding=encoding)
            except UnicodeDecodeError:
                # Try binary read
                content = target.read_bytes().decode('utf-8', errors='replace')
            
            return {
                "success": True,
                "type": "file",
                "path": str(path),
                "content": content,
                "size": len(content),
                "lines": content.count('\n') + 1
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {path}", "path": path}
        except Exception as e:
            return {"success": False, "error": f"Unexpected error: {str(e)}", "path": path}
    
    def write(self, path: str, content: str, backup: bool = True, encoding: str = 'utf-8') -> Dict:
        try:
            target = self._resolve_path(path)
            backup_path = None
            
            if backup and target.exists():
                backup_path = self._create_backup(target)
            
            # Ensure parent directory exists
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except Exception as e:
                return {"success": False, "error": f"Cannot create directory: {e}", "path": path}
            
            target.write_text(content, encoding=encoding)
            
            return {
                "success": True,
                "path": str(path),
                "bytes_written": len(content.encode(encoding)),
                "backup_created": backup_path
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {path}", "path": path}
        except Exception as e:
            return {"success": False, "error": f"Unexpected error: {str(e)}", "path": path}
    
    def edit(self, path: str, find: str, replace: str, regex: bool = False) -> Dict:
        try:
            target = self._resolve_path(path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {path}"}
            
            if target.is_dir():
                return {"success": False, "error": f"Path is a directory: {path}"}
            
            content = target.read_text(encoding='utf-8')
            
            if regex:
                import re
                new_content, count = re.subn(find, replace, content)
                if count == 0:
                    return {"success": False, "error": f"Pattern not found in file: {find}"}
            else:
                if find not in content:
                    return {"success": False, "error": f"Text not found in file: {find[:50]}"}
                new_content = content.replace(find, replace, 1)
            
            backup_path = self._create_backup(target)
            target.write_text(new_content, encoding='utf-8')
            
            return {
                "success": True,
                "path": str(path),
                "backup_created": backup_path,
                "modified": True
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except Exception as e:
            return {"success": False, "error": str(e), "path": path}
    
    def delete(self, path: str, backup: bool = True) -> Dict:
        try:
            target = self._resolve_path(path)
            
            if not target.exists():
                return {"success": False, "error": f"File not found: {path}"}
            
            backup_path = None
            if backup and target.is_file():
                backup_path = self._create_backup(target)
            
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            
            return {
                "success": True,
                "path": str(path),
                "backup_created": backup_path
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e), "path": path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {path}", "path": path}
        except Exception as e:
            return {"success": False, "error": str(e), "path": path}
    
    def search(self, pattern: str, path: str = ".", recursive: bool = True) -> Dict:
        try:
            target = self._resolve_path(path)
            
            if recursive:
                matches = list(target.rglob(pattern))
            else:
                matches = list(target.glob(pattern))
            
            result = []
            for item in matches:
                try:
                    stat = item.stat()
                    result.append({
                        "path": str(item.relative_to(self.base_path)),
                        "type": "directory" if item.is_dir() else "file",
                        "size": stat.st_size if item.is_file() else None,
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat()
                    })
                except (OSError, ValueError):
                    continue
            
            return {
                "success": True,
                "pattern": pattern,
                "path": str(path),
                "matches": result,
                "count": len(result)
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def grep(self, pattern: str, path: str = ".", file_pattern: str = "*") -> Dict:
        try:
            import re
            target = self._resolve_path(path)
            matches = []
            
            for file_path in target.rglob(file_pattern):
                if not file_path.is_file():
                    continue
                
                # Skip binary files
                try:
                    with open(file_path, 'rb') as f:
                        chunk = f.read(1024)
                        if b'\x00' in chunk:  # Likely binary
                            continue
                except:
                    continue
                
                try:
                    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                        for line_num, line in enumerate(f, 1):
                            if re.search(pattern, line):
                                matches.append({
                                    "file": str(file_path.relative_to(self.base_path)),
                                    "line": line_num,
                                    "content": line.strip()[:200]
                                })
                except Exception:
                    continue
            
            return {
                "success": True,
                "pattern": pattern,
                "matches": matches,
                "count": len(matches)
            }
            
        except ValueError as e:
            return {"success": False, "error": str(e)}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def exists(self, path: str) -> bool:
        try:
            return self._resolve_path(path).exists()
        except:
            return False
    
    def is_file(self, path: str) -> bool:
        try:
            target = self._resolve_path(path)
            return target.exists() and target.is_file()
        except:
            return False
    
    def is_dir(self, path: str) -> bool:
        try:
            target = self._resolve_path(path)
            return target.exists() and target.is_dir()
        except:
            return False

class CodeExecutor:
    SUPPORTED_LANGUAGES = {
        "python": (".py", ["python3"]),
        "javascript": (".js", ["node"]),
        "bash": (".sh", ["bash"]),
        "shell": (".sh", ["sh"])
    }
    
    def __init__(self, working_dir: str = ".", timeout: int = 30):
        self.working_dir = Path(working_dir).resolve()
        self.default_timeout = timeout
    
    async def run(self, language: str, code: str, timeout: int = None) -> Dict:
        language = language.lower()
        
        if language not in self.SUPPORTED_LANGUAGES:
            return {
                "success": False,
                "error": f"Language '{language}' not supported. Supported: {list(self.SUPPORTED_LANGUAGES.keys())}"
            }
        
        if not code.strip():
            return {"success": False, "error": "Empty code"}
        
        ext, cmd = self.SUPPORTED_LANGUAGES[language]
        actual_timeout = timeout or self.default_timeout
        
        # Create temp file in working directory
        try:
            with tempfile.NamedTemporaryFile(
                mode='w',
                suffix=ext,
                delete=False,
                dir=str(self.working_dir),
                encoding='utf-8'
            ) as f:
                f.write(code)
                temp_path = f.name
        except Exception as e:
            return {"success": False, "error": f"Failed to create temp file: {e}"}
        
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                temp_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(self.working_dir)
            )
            
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=actual_timeout
                )
                
                return {
                    "success": process.returncode == 0,
                    "returncode": process.returncode,
                    "stdout": stdout.decode('utf-8', errors='replace'),
                    "stderr": stderr.decode('utf-8', errors='replace')
                }
                
            except asyncio.TimeoutError:
                try:
                    process.kill()
                    await process.wait()
                except:
                    pass
                return {
                    "success": False,
                    "error": f"Execution timed out after {actual_timeout}s"
                }
                
        except Exception as e:
            return {"success": False, "error": f"Execution error: {e}"}
            
        finally:
            # Cleanup temp file
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
            except:
                pass

def get_tools(base_path: str = ".") -> Tuple[FileManager, CodeExecutor]:
    return FileManager(base_path), CodeExecutor(base_path)
"""

with open(os.path.join(BASE, "agentic_tools.py"), "w") as f:
    f.write(at)
print("Created agentic_tools.py (fixed)")

# Fixed ai_agent.py - BUG FIX: changed x.get('stdout') to x.get('stdout') should be x.get('stdout') but executor returns 'stdout'
# Wait no, looking at CodeExecutor it returns: "stdout": stdout.decode()
# So the key IS 'stdout', not 'out'. Let me check...
# Ah in previous version I had 'out' but fixed version uses 'stdout'. Let's make sure it's consistent.

