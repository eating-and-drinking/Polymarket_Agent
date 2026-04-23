"""Root test configuration"""
import sys
from pathlib import Path

# Add project root to path so 'schemas', 'core', etc. resolve correctly
# This must be done BEFORE pytest collects modules
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))
