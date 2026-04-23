"""Test configuration"""
import sys
from pathlib import Path

# Add project root to path so 'schemas', 'core', etc. resolve correctly
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))
