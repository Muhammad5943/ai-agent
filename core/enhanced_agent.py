# enhanced_agent.py - Enhanced CodingAgent dengan Advanced Capabilities

import os
import json
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass
from datetime import datetime

from core.advanced_prompts import get_enhanced_system_prompt, get_task_specific_prompt
from core.bilingual_support import detect_language, get_system_prompt_bilingual
from core.advanced_tools import (
    AdvancedDebugTools, CodeAnalysisTools, TestingTools, PerformanceTools,
    register_advanced_tools
)
from core.learning_engine import LearningMemory, IntelligentAssistant
from skills import register_all_skills
from core.llm_provider import LLMProvider
from tools.terminal_tools import ToolRegistry


@dataclass
class TaskContext:
    """Context tentang task yang sedang dikerjakan"""
    task_type: str  # 'debug', 'generate', 'analyze', 'test', 'optimize'
    description: str
    file_paths: List[str] = None
    error_message: str = None
    code_snippet: str = None
    language: str = None
    tags: List[str] = None
    
    def to_dict(self) -> Dict:
        return {
            k: v for k, v in self.__dict__.items()
        }


class EnhancedCodingAgent:
    """
    Enhanced CodingAgent dengan:
    - Advanced debugging & analysis tools
    - Learning dari history (memory system)
    - Task-aware system prompts
    - Code quality analysis
    - Performance optimization suggestions
    """
    
    def __init__(self, 
                 provider: LLMProvider, 
                 tool_registry: ToolRegistry,
                 memory_dir: str = ".agent_memory"):
        
        self.provider = provider
        self.tool_registry = tool_registry
        
        # Initialize advanced tools
        self.debug_tools = AdvancedDebugTools(".")
        self.analysis_tools = CodeAnalysisTools(".")
        self.testing_tools = TestingTools(".")
        self.performance_tools = PerformanceTools(".")
        
        # Initialize learning system
        self.memory = LearningMemory(memory_dir)
        self.intelligent_assistant = IntelligentAssistant(self, self.memory)
        
        # Register advanced tools
        register_advanced_tools(tool_registry)
        
        # Task context tracking
        self.current_task: Optional[TaskContext] = None
        self.conversation_history: List[Dict] = []
    
    def _detect_task_type(self, user_message: str) -> str:
        """Detect task type dari user message"""
        message_lower = user_message.lower()
        
        debug_keywords = ['debug', 'error', 'bug', 'fix', 'wrong', 'crash', 'fail', 'exception']
        generate_keywords = ['generate', 'create', 'write', 'implement', 'build', 'make', 'code']
        test_keywords = ['test', 'unit test', 'coverage', 'pytest', 'validate']
        optimize_keywords = ['optimize', 'performance', 'speed', 'efficient', 'fast']
        analyze_keywords = ['analyze', 'review', 'audit', 'check', 'examine']
        
        if any(kw in message_lower for kw in debug_keywords):
            return "debug"
        elif any(kw in message_lower for kw in generate_keywords):
            return "generate"
        elif any(kw in message_lower for kw in test_keywords):
            return "test"
        elif any(kw in message_lower for kw in optimize_keywords):
            return "optimize"
        elif any(kw in message_lower for kw in analyze_keywords):
            return "analyze"
        else:
            return "general"
    
    def _prepare_enhanced_context(self, messages: List[Dict]) -> str:
        """Prepare enhanced context from recent conversation"""
        context_parts = []
        
        # Add recent error insights from memory
        error_insights = self.memory.get_error_insights()[:3]
        if error_insights:
            context_parts.append("\n=== RECENT ERROR PATTERNS ===")
            for insight in error_insights:
                context_parts.append(f"- {insight['type']}: {insight['frequency']} occurrences")
                if insight['known_solutions']:
                    context_parts.append(f"  Known solutions: {', '.join(insight['known_solutions'][:2])}")
        
        # Add learned patterns
        patterns = self.memory.recall_pattern(limit=3) if hasattr(self.memory, 'recall_pattern') else []
        if patterns:
            context_parts.append("\n=== RELEVANT PATTERNS ===")
            for pattern in patterns[:3]:
                context_parts.append(f"- {pattern.get('description', 'Unknown')}")
        
        return "".join(context_parts)
    
    def run(self,
            messages: List[Dict],
            model: str,
            workspace_path: str,
            temperature: float = 0.2,
            max_tokens: int = 2048,
            max_iterations: int = 8,
            on_chunk: Optional[Callable] = None,
            on_tool_start: Optional[Callable] = None,
            on_tool_end: Optional[Callable] = None) -> List[Dict]:
        
        """
        Enhanced run dengan task-aware prompting & memory integration
        """
        
        # Detect task type
        last_user_msg = next(
            (m.get("content", "") for m in reversed(messages) if m["role"] == "user"),
            ""
        )
        if isinstance(last_user_msg, list):
            last_user_msg = next(
                (item.get("text", "") for item in last_user_msg if isinstance(item, dict)),
                ""
            )
        
        task_type = self._detect_task_type(last_user_msg)
        detected_language = detect_language(last_user_msg)
        
        self.current_task = TaskContext(
            task_type=task_type,
            description=last_user_msg,
            language="python"  # Default, detect dari file if needed
        )
        
        # Get task-specific system prompt with bilingual support
        system_prompt = get_system_prompt_bilingual(
            workspace_path, 
            mode=task_type, 
            language=detected_language
        )
        
        # Add learning context
        learning_context = self._prepare_enhanced_context(messages)
        if learning_context:
            system_prompt += "\n" + learning_context
        
        # Prepare API messages
        api_messages = [{"role": "system", "content": system_prompt}]
        
        for msg in messages:
            msg_copy = msg.copy()
            api_messages.append(msg_copy)
        
        iteration = 0
        new_history = []
        
        while iteration < max_iterations:
            iteration += 1
            
            openai_tools = self.tool_registry.to_openai_tools()
            full_response = ""
            tool_calls_detected = []
            
            # Chat with LLM
            stream = self.provider.chat_stream(
                messages=api_messages,
                model=model,
                tools=openai_tools,
                temperature=temperature,
                max_tokens=max_tokens
            )
            
            for chunk in stream:
                if chunk["type"] == "content":
                    delta = chunk["delta"]
                    full_response += delta
                    if on_chunk:
                        on_chunk(delta)
                elif chunk["type"] == "tool_calls":
                    tool_calls_detected = chunk["tool_calls"]
            
            # Handle tool execution
            if tool_calls_detected:
                assistant_msg = {
                    "role": "assistant",
                    "content": full_response,
                    "tool_calls": tool_calls_detected
                }
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)
                
                # Execute tools
                for tool_call in tool_calls_detected:
                    tool_name = tool_call.get("function", {}).get("name", "")
                    tool_args = json.loads(tool_call.get("function", {}).get("arguments", "{}"))
                    
                    if on_tool_start:
                        on_tool_start(tool_name, tool_args)
                    
                    # Execute tool
                    try:
                        tool_fn = self.tool_registry.get(tool_name)
                        if tool_fn:
                            result = tool_fn(**tool_args)
                        else:
                            result = {"error": f"Tool not found: {tool_name}"}
                    except (KeyError, TypeError, ValueError) as e:
                        result = {"error": f"Invalid tool arguments: {str(e)}", "type": "invalid_arguments"}
                    except (ConnectionError, TimeoutError) as e:
                        result = {"error": f"Connection failed: {str(e)}", "type": "connection_error"}
                    except Exception as e:
                        result = {"error": f"Tool execution failed: {str(e)}", "type": "execution_error"}
                    
                    # Log tools results untuk learning
                    if tool_name == "analyze_error" and result.get("type"):
                        self.memory.log_error(
                            error_type=result.get("type"),
                            error_msg=tool_args.get("error_message", ""),
                            context={"task": self.current_task.to_dict()}
                        )
                    
                    if on_tool_end:
                        on_tool_end(tool_name, json.dumps(result))
                    
                    # Add tool result
                    tool_result_msg = {
                        "role": "tool",
                        "content": json.dumps(result),
                        "tool_call_id": tool_call.get("id")
                    }
                    api_messages.append(tool_result_msg)
            else:
                # No more tool calls - conversation complete
                assistant_msg = {
                    "role": "assistant",
                    "content": full_response
                }
                api_messages.append(assistant_msg)
                new_history.append(assistant_msg)
                
                # Learn from successful interaction
                if full_response and len(full_response) > 50:
                    self.memory.save_solution(
                        problem=self.current_task.description,
                        solution=full_response[:500],
                        language=self.current_task.language,
                        tags=[self.current_task.task_type]
                    )
                
                break
        
        # Store in conversation history
        self.conversation_history.extend(new_history)
        
        return new_history
    
    def get_agent_stats(self) -> Dict:
        """Get agent statistics & insights"""
        memory_stats = self.memory.get_stats()
        
        return {
            "memory_system": memory_stats,
            "current_task": self.current_task.to_dict() if self.current_task else None,
            "conversation_turns": len(self.conversation_history),
            "suggestions": self.memory.suggest_next_action() if hasattr(self.memory, 'suggest_next_action') else []
        }


# Helper function to create enhanced agent
def create_enhanced_agent(provider: LLMProvider, 
                         tool_registry: ToolRegistry,
                         memory_dir: str = ".agent_memory") -> EnhancedCodingAgent:
    """Factory function untuk create enhanced agent"""
    return EnhancedCodingAgent(provider, tool_registry, memory_dir)
