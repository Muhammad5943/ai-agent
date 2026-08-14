#!/usr/bin/env python3
"""
Integration script untuk activate enhancements di app.py
Run: python integrate_enhancements.py
"""

import os
import re
from pathlib import Path

def backup_file(file_path):
    """Create backup of original file"""
    backup_path = f"{file_path}.backup"
    if not os.path.exists(backup_path):
        with open(file_path, 'r') as f:
            content = f.read()
        with open(backup_path, 'w') as f:
            f.write(content)
        print(f"✅ Backup created: {backup_path}")
    return backup_path

def update_app_py():
    """Update app.py to use enhanced agent"""
    app_path = "app.py"
    
    if not os.path.exists(app_path):
        print("❌ app.py not found")
        return False
    
    # Backup
    backup_file(app_path)
    
    with open(app_path, 'r') as f:
        content = f.read()
    
    # Add imports
    import_section = """import streamlit as st
import os
import json
from core import OLLAMA_BASE_URL, DEFAULT_WORKSPACE
from core import OllamaProvider, OpenAIProvider, CodingAgent
from core.enhanced_agent import EnhancedCodingAgent
from core.advanced_tools import register_advanced_tools
from core.learning_engine import LearningMemory
from tools import get_default_registry
from ui import apply_styling, init_session_state, render_sidebar, render_file_uploader, render_chat_history"""
    
    # Replace old imports
    old_import_pattern = r'from tools import get_default_registry\nfrom ui import.*'
    if re.search(old_import_pattern, content):
        print("✅ Updating imports in app.py...")
        content = re.sub(
            r'(from core import.*\n.*from tools)',
            import_section + '\n\nfrom tools',
            content,
            count=1
        )
    
    # Replace agent instantiation
    old_agent = r'agent = CodingAgent\(provider=llm_provider, tool_registry=tool_registry\)'
    new_agent = 'agent = EnhancedCodingAgent(provider=llm_provider, tool_registry=tool_registry, memory_dir=os.path.join(workspace_path, ".agent_memory"))'
    
    if re.search(old_agent, content):
        print("✅ Updating agent instantiation...")
        content = re.sub(old_agent, new_agent, content)
    
    # Add memory display in sidebar
    sidebar_section = """
# Display enhanced statistics
with st.sidebar:
    st.divider()
    st.markdown("### 🧠 Agent Intelligence")
    
    if st.button("Show Agent Stats"):
        try:
            stats = agent.get_agent_stats()
            if stats.get("memory_system"):
                col1, col2 = st.columns(2)
                with col1:
                    st.metric("Patterns Learned", stats["memory_system"].get("patterns_learned", 0))
                    st.metric("Errors Tracked", stats["memory_system"].get("errors_encountered", 0))
                with col2:
                    st.metric("Solutions Saved", stats["memory_system"].get("solutions_saved", 0))
                    st.metric("Knowledge Facts", stats["memory_system"].get("knowledge_facts", 0))
                
                # Show suggestions
                if stats.get("suggestions"):
                    st.write("**Next Actions:**")
                    for suggestion in stats["suggestions"][:3]:
                        st.info(suggestion)
        except Exception as e:
            st.warning(f"Could not load stats: {e}")
"""
    
    # Insert after render_sidebar section
    if "render_sidebar" in content and "Display enhanced statistics" not in content:
        print("✅ Adding statistics display in sidebar...")
        content = content.replace(
            "config = render_sidebar(ollama_base_provider)",
            "config = render_sidebar(ollama_base_provider)" + sidebar_section
        )
    
    # Write updated file
    with open(app_path, 'w') as f:
        f.write(content)
    
    print(f"✅ app.py updated successfully")
    return True


def create_demo_commands():
    """Create demo commands file"""
    demo_file = "DEMO_COMMANDS.txt"
    
    demo_content = """
=== DEMO COMMANDS TO TEST ENHANCEMENTS ===

1. DEBUG MODE
   Prompt: "I'm getting AttributeError: 'NoneType' object has no attribute 'value'. 
            Can you debug this? The error happens in my code when processing user input."
   
   Expected: Agent will:
   - Use DEBUG_SYSTEM_PROMPT
   - Ask for error details & code
   - Use analyze_error tool
   - Suggest fixes & prevention
   - Log error untuk history

2. CODE GENERATION MODE
   Prompt: "Generate a Python function that validates email addresses. 
            Include error handling, docstring, and test cases."
   
   Expected: Agent will:
   - Use CODE_GENERATION_SYSTEM_PROMPT
   - Design architecture
   - Generate complete code with tests
   - Explain design decisions
   - Save solution for reuse

3. CODE ANALYSIS MODE
   Prompt: "Analyze my code for quality issues. 
            Check for complexity, duplicates, and best practices."
   
   Expected: Agent will:
   - Use ANALYSIS_SYSTEM_PROMPT
   - find_code_issues() tool
   - analyze_code_complexity() tool
   - Generate report with suggestions
   - Learn patterns

4. TESTING MODE
   Prompt: "Help me write comprehensive unit tests for my authentication module."
   
   Expected: Agent will:
   - Use task-specific prompts
   - suggest_tests() tool
   - Generate test templates
   - Include edge cases

5. MEMORY CHECK
   In sidebar: Click "Show Agent Stats"
   
   Expected: See:
   - Patterns Learned count
   - Errors Tracked
   - Solutions Saved
   - Knowledge Facts

6. REPEATED ERROR
   After debugging one error, try similar error again
   
   Expected: Agent will:
   - Recognize similar error dari history
   - Suggest known solutions faster
   - Increase efficiency

=== CHECKING MEMORY FILES ===

After interactions, check:
  .agent_memory/patterns.json      - Learned patterns
  .agent_memory/errors.json        - Error history
  .agent_memory/solutions.json     - Successful solutions
  .agent_memory/knowledge.json     - Knowledge base

=== PERFORMANCE METRICS ===

Before enhancement: Agent gives generic responses
After enhancement: Agent is context-aware, learns, & gives specific solutions

Track improvement:
- Response quality
- Solution reusability  
- Error frequency reduction
- Memory growth
"""
    
    with open(demo_file, 'w') as f:
        f.write(demo_content)
    
    print(f"✅ Demo commands created: {demo_file}")


def verify_files():
    """Verify all enhancement files exist"""
    required_files = [
        "core/advanced_prompts.py",
        "core/advanced_tools.py",
        "core/learning_engine.py",
        "core/enhanced_agent.py",
        "ENHANCEMENT_GUIDE.md"
    ]
    
    all_exist = True
    for file in required_files:
        if os.path.exists(file):
            print(f"✅ {file}")
        else:
            print(f"❌ {file} - MISSING!")
            all_exist = False
    
    return all_exist


def main():
    """Main integration flow"""
    print("""
╔═══════════════════════════════════════════════════════════╗
║   AI Agent Enhancement Integration Script                ║
║   Menambahkan Advanced Debugging & Code Generation       ║
╚═══════════════════════════════════════════════════════════╝
    """)
    
    print("\n📋 Verifying enhancement files...")
    if not verify_files():
        print("\n❌ Some files missing. Please create them first.")
        return False
    
    print("\n🔧 Updating app.py...")
    if not update_app_py():
        print("\n❌ Failed to update app.py")
        return False
    
    print("\n📝 Creating demo commands...")
    create_demo_commands()
    
    print("\n" + "="*60)
    print("✅ INTEGRATION COMPLETE!")
    print("="*60)
    print("""
Next steps:

1. Review app.py changes:
   git diff app.py

2. Test the enhancements:
   streamlit run app.py

3. Try the demo commands from DEMO_COMMANDS.txt

4. Check memory system:
   - Interact with agent
   - Check .agent_memory/ folder
   - View Agent Stats in sidebar

5. Read documentation:
   cat ENHANCEMENT_GUIDE.md

For troubleshooting, see ENHANCEMENT_GUIDE.md section "Troubleshooting"

Happy intelligent debugging! 🚀
    """)
    
    return True


if __name__ == "__main__":
    import sys
    
    try:
        success = main()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\n❌ Error during integration: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
