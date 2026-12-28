"""Static SQL Server execution-plan analysis.

The toolkit reads ShowPlan XML, explains cost and warning hotspots, proposes
missing-index DDL, and compares a candidate plan with a baseline. It never
connects to a database or executes SQL.
"""

__version__ = "0.1.0rc1"
