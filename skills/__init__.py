# __init__.py - Skills package initialization

from .file_operations import (
    FileOperationsSkill,
    register_file_operations_skill
)

from .terminal_execution import (
    TerminalExecutionSkill,
    AdvancedTerminalSkill,
    register_terminal_execution_skill
)

from .code_analysis import (
    CodeAnalysisSkill,
    register_code_analysis_skill
)

from .memories import (
    MemoriesSkill,
    register_memories_skill
)

__all__ = [
    # File Operations
    'FileOperationsSkill',
    'register_file_operations_skill',
    
    # Terminal Execution
    'TerminalExecutionSkill',
    'AdvancedTerminalSkill',
    'register_terminal_execution_skill',
    
    # Code Analysis
    'CodeAnalysisSkill',
    'register_code_analysis_skill',
    
    # Memories
    'MemoriesSkill',
    'register_memories_skill',
]


def register_all_skills(registry):
    """
    Register all available skills with the agent's tool registry
    
    Args:
        registry: Tool registry to register skills with
    
    Returns:
        Dict of all registered skill instances
    """
    
    skills = {}
    
    # Register file operations
    skills['file_operations'] = register_file_operations_skill(registry)
    
    # Register terminal execution
    skills['terminal'] = register_terminal_execution_skill(registry)
    
    # Register code analysis
    skills['code_analysis'] = register_code_analysis_skill(registry)
    
    # Register memories
    skills['memories'] = register_memories_skill(registry)
    
    return skills
