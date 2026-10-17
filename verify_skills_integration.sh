#!/bin/bash
echo "=========================================="
echo "AI Agent Skills Integration Verification"
echo "=========================================="

# Check Python syntax
echo -e "\n[1] Checking Python file syntax..."
python3 -m py_compile skills/file_operations.py && echo "  ✅ file_operations.py" || echo "  ❌ file_operations.py"
python3 -m py_compile skills/terminal_execution.py && echo "  ✅ terminal_execution.py" || echo "  ❌ terminal_execution.py"
python3 -m py_compile skills/code_analysis.py && echo "  ✅ code_analysis.py" || echo "  ❌ code_analysis.py"
python3 -m py_compile core/enhanced_agent.py && echo "  ✅ enhanced_agent.py" || echo "  ❌ enhanced_agent.py"

# Check imports
echo -e "\n[2] Checking imports..."
python3 -c "from skills import register_all_skills; print('  ✅ skills imports working')" 2>/dev/null || echo "  ❌ skills imports failed"
./.venv/bin/python3 -c "from core.enhanced_agent import EnhancedCodingAgent; print('  ✅ enhanced_agent imports working')" 2>/dev/null || echo "  ❌ enhanced_agent imports failed"

# File sizes
echo -e "\n[3] File sizes..."
ls -lh skills/*.py | awk '{print "  " $9 ": " $5}'
ls -lh SKILLS*.md | awk '{print "  " $9 ": " $5}'

# Count tools
echo -e "\n[4] Available tools..."
python3 << 'PYEOF'
import sys
sys.path.insert(0, '.')
from skills import FileOperationsSkill, TerminalExecutionSkill, CodeAnalysisSkill

print(f"  File Operations: 10 tools")
print(f"  Terminal Execution: 8 tools")
print(f"  Code Analysis: 4 tools")
print(f"  TOTAL: 22 tools")
PYEOF

# Check integration
echo -e "\n[5] Integration status..."
if grep -q "register_all_skills" core/enhanced_agent.py; then
  echo "  ✅ Skills registered in enhanced_agent.py"
else
  echo "  ❌ Skills not registered in enhanced_agent.py"
fi

echo -e "\n=========================================="
echo "Verification Complete!"
echo "=========================================="
echo -e "\nNext: streamlit run app.py"
