# learning_engine.py - AI Agent Memory & Learning System

import os
import json
import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
from collections import defaultdict
import re

class LearningMemory:
    """Sistem memory untuk menyimpan & belajar dari history"""
    
    def __init__(self, memory_dir: str = ".agent_memory"):
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(exist_ok=True)
        
        self.patterns_file = self.memory_dir / "patterns.json"
        self.knowledge_file = self.memory_dir / "knowledge.json"
        self.errors_file = self.memory_dir / "errors.json"
        self.solutions_file = self.memory_dir / "solutions.json"
        
        self.patterns = self._load_json(self.patterns_file)
        self.knowledge = self._load_json(self.knowledge_file)
        self.errors = self._load_json(self.errors_file)
        self.solutions = self._load_json(self.solutions_file)
    
    def _load_json(self, file_path: Path) -> Dict:
        """Load JSON file safely"""
        try:
            if file_path.exists():
                with open(file_path, 'r') as f:
                    return json.load(f)
        except:
            pass
        return {}
    
    def _save_json(self, file_path: Path, data: Dict) -> bool:
        """Save JSON file safely"""
        try:
            with open(file_path, 'w') as f:
                json.dump(data, f, indent=2, default=str)
            return True
        except Exception as e:
            print(f"Error saving {file_path}: {e}")
            return False
    
    def _get_pattern_key(self, pattern_type: str, content: str) -> str:
        """Generate unique key untuk pattern"""
        hash_val = hashlib.md5(content.encode()).hexdigest()[:8]
        return f"{pattern_type}_{hash_val}"
    
    # === PATTERN LEARNING ===
    def learn_pattern(self, pattern_type: str, description: str, content: str, 
                     tags: List[str] = None, metadata: Dict = None) -> str:
        """
        Learn & store pattern untuk future reference
        
        pattern_type: 'debug', 'error_fix', 'code_snippet', 'optimization', etc.
        """
        key = self._get_pattern_key(pattern_type, content)
        
        self.patterns[key] = {
            "type": pattern_type,
            "description": description,
            "content": content,
            "tags": tags or [],
            "metadata": metadata or {},
            "created_at": datetime.now().isoformat(),
            "usage_count": self.patterns.get(key, {}).get("usage_count", 0) + 1,
            "last_used": datetime.now().isoformat()
        }
        
        self._save_json(self.patterns_file, self.patterns)
        return key
    
    def recall_pattern(self, pattern_type: str = None, query: str = None, tags: List[str] = None, limit: int = None) -> List[Dict]:
        """Recall learned patterns based on search criteria"""
        results = []
        
        for key, pattern in self.patterns.items():
            # Filter by type
            if pattern_type and pattern["type"] != pattern_type:
                continue
            
            # Filter by tags
            if tags and not any(tag in pattern["tags"] for tag in tags):
                continue
            
            # Search in description/content
            if query:
                query_lower = query.lower()
                if not (query_lower in pattern["description"].lower() or 
                       query_lower in pattern["content"].lower()):
                    continue
            
            results.append(pattern)
        
        # Sort by relevance (usage count, recency)
        results.sort(key=lambda x: (-x["usage_count"], -datetime.fromisoformat(x["last_used"]).timestamp()))
        
        if limit is not None:
            results = results[:limit]
            
        return results
    
    # === ERROR TRACKING ===
    def log_error(self, error_type: str, error_msg: str, context: Dict = None,
                 solution: str = None, file_path: str = None) -> str:
        """Log error untuk future reference"""
        error_id = hashlib.md5(f"{error_type}{error_msg}".encode()).hexdigest()[:12]
        
        if error_id not in self.errors:
            self.errors[error_id] = {
                "type": error_type,
                "message": error_msg,
                "first_seen": datetime.now().isoformat(),
                "count": 0,
                "solutions": [],
                "contexts": [],
                "related_files": []
            }
        
        # Update error record
        self.errors[error_id]["count"] += 1
        self.errors[error_id]["last_seen"] = datetime.now().isoformat()
        
        if context:
            self.errors[error_id]["contexts"].append(context)
        
        if file_path and file_path not in self.errors[error_id]["related_files"]:
            self.errors[error_id]["related_files"].append(file_path)
        
        if solution and solution not in self.errors[error_id]["solutions"]:
            self.errors[error_id]["solutions"].append(solution)
        
        self._save_json(self.errors_file, self.errors)
        return error_id
    
    def get_error_insights(self, error_type: str = None) -> List[Dict]:
        """Get insights dari recorded errors"""
        insights = []
        
        for error_id, error_data in self.errors.items():
            if error_type and error_data["type"] != error_type:
                continue
            
            insight = {
                "error_id": error_id,
                "type": error_data["type"],
                "message": error_data["message"],
                "frequency": error_data["count"],
                "known_solutions": error_data["solutions"],
                "affected_files": error_data["related_files"],
                "first_seen": error_data["first_seen"],
                "last_seen": error_data.get("last_seen")
            }
            insights.append(insight)
        
        # Sort by frequency
        insights.sort(key=lambda x: -x["frequency"])
        return insights
    
    # === SOLUTION TRACKING ===
    def save_solution(self, problem: str, solution: str, language: str = None,
                     success_rate: float = 1.0, tags: List[str] = None) -> str:
        """Save successful solution untuk future reference"""
        sol_id = hashlib.md5(problem.encode()).hexdigest()[:12]
        
        self.solutions[sol_id] = {
            "problem": problem,
            "solution": solution,
            "language": language,
            "success_rate": success_rate,
            "tags": tags or [],
            "saved_at": datetime.now().isoformat(),
            "uses": 0
        }
        
        self._save_json(self.solutions_file, self.solutions)
        return sol_id
    
    def find_solution(self, query: str, language: str = None) -> Optional[Dict]:
        """Find similar solution dari history"""
        best_match = None
        best_score = 0
        
        query_words = set(query.lower().split())
        
        for sol_id, solution in self.solutions.items():
            if language and solution.get("language") != language:
                continue
            
            # Calculate similarity
            problem_words = set(solution["problem"].lower().split())
            similarity = len(query_words & problem_words) / len(query_words | problem_words)
            
            score = similarity * solution.get("success_rate", 1.0)
            
            if score > best_score:
                best_score = score
                best_match = solution
                best_match["sol_id"] = sol_id
        
        if best_match and best_score > 0.3:
            # Update usage count
            self.solutions[best_match["sol_id"]]["uses"] += 1
            self._save_json(self.solutions_file, self.solutions)
            return best_match
        
        return None
    
    # === KNOWLEDGE BASE ===
    def add_knowledge(self, subject: str, fact: str, context: str = None, 
                     confidence: float = 1.0) -> None:
        """Add general knowledge / best practices"""
        if subject not in self.knowledge:
            self.knowledge[subject] = []
        
        self.knowledge[subject].append({
            "fact": fact,
            "context": context,
            "confidence": confidence,
            "learned_at": datetime.now().isoformat()
        })
        
        self._save_json(self.knowledge_file, self.knowledge)
    
    def get_knowledge(self, subject: str = None) -> Dict:
        """Retrieve knowledge"""
        if subject:
            return {subject: self.knowledge.get(subject, [])}
        return self.knowledge
    
    # === STATISTICS ===
    def get_stats(self) -> Dict:
        """Get learning statistics"""
        return {
            "patterns_learned": len(self.patterns),
            "errors_encountered": len(self.errors),
            "solutions_saved": len(self.solutions),
            "knowledge_facts": sum(len(v) for v in self.knowledge.values()),
            "patterns_by_type": self._count_by_key("type", self.patterns),
            "errors_by_type": self._count_by_key("type", self.errors),
            "most_frequent_errors": self.get_error_insights()[:5],
            "memory_dir": str(self.memory_dir)
        }
    
    def _count_by_key(self, key: str, data: Dict) -> Dict:
        """Count items by key value"""
        counts = defaultdict(int)
        for item in data.values():
            if key in item:
                counts[item[key]] += 1
        return dict(counts)


class IntelligentAssistant:
    """Wrapper untuk enhance agent dengan learning capabilities"""
    
    def __init__(self, base_agent, memory: LearningMemory):
        self.agent = base_agent
        self.memory = memory
    
    def analyze_with_history(self, query: str, context: Dict = None) -> Dict:
        """Analyze query dengan learning dari history"""
        
        # Try to find similar problems
        solution = self.memory.find_solution(query)
        
        result = {
            "query": query,
            "from_history": solution is not None,
            "suggested_solution": solution
        }
        
        # Learn dari context jika tersedia
        if context:
            tags = context.get("tags", [])
            self.memory.learn_pattern(
                pattern_type=context.get("type", "general"),
                description=query,
                content=str(context.get("code", "")),
                tags=tags
            )
        
        return result
    
    def debug_with_history(self, error: str, context: Dict = None) -> Dict:
        """Debug dengan learn dari error history"""
        
        # Log error
        self.memory.log_error(
            error_type=context.get("type", "unknown") if context else "unknown",
            error_msg=error,
            context=context,
            file_path=context.get("file") if context else None
        )
        
        # Check if similar error was seen before
        insights = self.memory.get_error_insights()
        similar_error = None
        
        for insight in insights:
            if insight["message"].lower() in error.lower() or error.lower() in insight["message"].lower():
                similar_error = insight
                break
        
        return {
            "error": error,
            "seen_before": similar_error is not None,
            "frequency": similar_error["frequency"] if similar_error else 0,
            "known_solutions": similar_error["known_solutions"] if similar_error else [],
            "affected_files": similar_error["affected_files"] if similar_error else []
        }
    
    def suggest_next_action(self) -> List[str]:
        """Suggest next action based on learning patterns"""
        stats = self.memory.get_stats()
        suggestions = []
        
        # Most frequent errors
        if stats["most_frequent_errors"]:
            error = stats["most_frequent_errors"][0]
            suggestions.append(f"Fix recurring error: {error['type']} ({error['frequency']} times)")
        
        # Pattern recommendations
        if stats["patterns_learned"] > 10:
            suggestions.append("Review learned patterns untuk improve reusability")
        
        # Knowledge gaps
        if len(stats["knowledge_facts"]) < len(stats["solutions_saved"]):
            suggestions.append("Document more best practices & knowledge")
        
        return suggestions


# Convenience function to initialize learning system
def init_learning_system(memory_dir: str = ".agent_memory") -> LearningMemory:
    """Initialize learning memory system"""
    return LearningMemory(memory_dir)
