#!/usr/bin/env python3
"""Integration script to activate skills in enhanced agent"""

import os
import re
from pathlib import Path

def backup_file(file_path):
    """Create backup of original file"""
    backup_path = f"{file_path}.backup2"
    if not os.path.exists(backup_path):
        with open(file_path, 'r') as f:
            content = f.read()
        with open(backup_path, 'w') as f:
            f.write(content)
        print(f"✅ Backup created: {backup_path}")
    return backup_path

def verify_skills():
    """Verify all skill files exist"""
    required_files = [
        "skills/__init__.py",
        "skills/file_operations.py",
        "skills/terminal_execution.py",
        "skills/code_analysis.py"
    ]
    
    all_exist = True
    for file in required_files:
        if os.path.exists(file):
            print(f"✅ {file}")
        else:
            print(f"❌ {file} - MISSING!")
            all_exist = False
    
    return all_exist

def update_enhanced_agent():
    """Update enhanced_agent.py to register skills"""
    agent_path = "core/enhanced_agent.py"
    
    if not os.path.exists(agent_path):
        print("❌ core/enhanced_agent.py not found")
        return False
    
    backup_file(agent_path)
    
    with open(agent_path, 'r') as f:
        content = f.read()
    
    # Add import for skills
    import_line = "from skills import register_all_skills"
    if import_line not in content:
        content = content.replace(
            "from core.learning_engine import LearningMemory, IntelligentAssistant",
            "from core.learning_engine import LearningMemory, IntelligentAssistant\nfrom skills import register_all_skills"
        )
        print("✅ Added skills import to enhanced_agent.py")
    
    # Update __init__ to register skills
    if "register_all_skills" not in content:
        content = content.replace(
            "register_advanced_tools(self.tool_registry)",
            "register_advanced_tools(self.tool_registry)\n        \n        # Register skills\n        register_all_skills(self.tool_registry)"
        )
        print("✅ Updated __init__ to register skills")
    
    with open(agent_path, 'w') as f:
        f.write(content)
    
    return True

def main():
    print("""
========================================================
     Skills Integration Script
     File Operations, Terminal, Code Analysis
========================================================
    """)
    
    print("\nVerifying skill files...")
    if not verify_skills():
        print("\nFAIL: Some skill files missing!")
        return False
    
    print("\nUpdating enhanced_agent.py...")
    if not update_enhanced_agent():
        print("\nFAIL: Could not update enhanced_agent.py")
        return False
    
    print("\n" + "="*60)
    print("SUCCESS: SKILLS INTEGRATION COMPLETE!")
    print("="*60)
    print("""
Next steps:

1. Start Streamlit app:
   streamlit run app.py

2. Skills now available in agent:
   - 10 File Operations tools
   - 8 Terminal Execution tools
   - 4 Code Analysis tools

3. Try prompts using skills:
   "Create folder src/models"
   "Generate Python code and save to file"
   "Analyze code quality in my project"

4. Read SKILLS_GUIDE.md for detailed info

Skills are integrated! Ready to use. 🚀
    """)
    
    return True

if __name__ == "__main__":
    import sys
    try:
        success = main()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\nERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
