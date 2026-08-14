# agent_core.py
import os, json, hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Any

@dataclass
class Thought:
    id: str; content: str; type: str; confidence: float
    timestamp: datetime = field(default_factory=datetime.now)

@dataclass
class Plan:
    id: str; goal: str; steps: List[Dict]; current_step: int = 0
    status: str = 'pending'
    created_at: datetime = field(default_factory=datetime.now)

class DeepLearner:
    def __init__(self, path=".memory"):
        self.path = path
        self.patterns = {}
        self.knowledge = {}
        os.makedirs(path, exist_ok=True)
        self._load()
    
    def _load(self):
        try:
            pf = os.path.join(self.path, "patterns.json")
            if os.path.exists(pf):
                with open(pf) as f: self.patterns = json.load(f)
        except: pass
    
    def _save(self):
        with open(os.path.join(self.path, "patterns.json"), "w") as f:
            json.dump(self.patterns, f, indent=2)
    
    def learn(self, inp: str, out: str, ctx=None):
        if not inp or not out:
            return {"error": "Empty pattern"}
        key = hashlib.md5(inp.encode()).hexdigest()[:12]
        self.patterns[key] = {"input": inp, "output": out, "ctx": ctx, "freq": self.patterns.get(key, {}).get("freq", 0)+1}
        self._save()
        return {"status": "learned", "total": len(self.patterns)}
    
    def predict(self, data: str):
        if not data: return {"prediction": None}
        best, score = None, 0
        words = set(data.lower().split())
        for p in self.patterns.values():
            s = len(words & set(p["input"].lower().split()))
            if s > score: score, best = s, p
        return best or {"prediction": None}
    
    def update_knowledge(self, subj: str, pred: str, obj: str, conf=1.0):
        if subj not in self.knowledge: self.knowledge[subj] = {}
        self.knowledge[subj][pred] = {"object": obj, "confidence": conf}
        self._save()
        return {"status": "updated"}

class ReasoningEngine:
    def __init__(self, learner):
        self.learner = learner
    
    async def reason(self, query, ctx=None, rtype="hybrid"):
        pred = self.learner.predict(query)
        conclusion = f"Analysis: {pred.get('output', 'no pattern')}"
        return {"conclusion": conclusion, "confidence": 0.8, "prediction": pred}

class Planner:
    def __init__(self, reasoner):
        self.reasoner = reasoner
        self.plans = {}
    
    async def create_plan(self, goal, constraints=None):
        pid = f"plan_{len(self.plans)}_{datetime.now().strftime('%H%M%S')}"
        steps = [{"id": f"s{i}", "action": a, "status": "pending"}
                 for i, a in enumerate(["gather", "analyze", "execute", "verify"])]
        self.plans[pid] = {"id": pid, "goal": goal, "steps": steps}
        return type("Plan", (), self.plans[pid])()
    
    async def execute_plan(self, pid, executor=None):
        plan = self.plans.get(pid)
        if not plan: return {"error": "Not found"}
        for step in plan["steps"]: step["status"] = "completed"
        return {"status": "completed"}
    
    def list_plans(self): return list(self.plans.keys())

def get_agent(mem=".memory"):
    l = DeepLearner(mem)
    r = ReasoningEngine(l)
    p = Planner(r)
    return {"learner": l, "reasoner": r, "planner": p}