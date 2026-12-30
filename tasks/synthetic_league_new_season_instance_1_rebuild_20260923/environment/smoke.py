import json
import subprocess
import sys


def run(interpreter, source):
    result = subprocess.run([interpreter, "-c", source], text=True, capture_output=True, check=True)
    print(json.dumps({"interpreter": interpreter, "stdout": result.stdout, "stderr": result.stderr}))


cp_source = """
model = cp_model.CpModel()
value = model.new_bool_var('value')
model.add(value == 1)
solver = cp_model.CpSolver()
solver.parameters.num_search_workers = 1
assert solver.solve(model) == cp_model.OPTIMAL
assert solver.value(value) == 1
result = milp([-1.0], integrality=[1], bounds=Bounds([0], [1]), options={'threads': 1})
assert result.success and result.fun == -1
print('CP-SAT and scipy MILP optimal')
"""
run(sys.executable, "from ortools.sat.python import cp_model\nfrom scipy.optimize import milp, Bounds\n" + cp_source)
run(sys.executable, "from scipy.optimize import milp, Bounds\nfrom ortools.sat.python import cp_model\n" + cp_source)
run("/opt/highs/bin/python", """
import highspy
highs = highspy.Highs()
highs.setOptionValue('threads', 1)
highs.setOptionValue('output_flag', False)
highs.addVariable(lb=0, ub=1, obj=-1, type=highspy.HighsVarType.kInteger)
assert highs.run() == highspy.HighsStatus.kOk
assert highs.getModelStatus() == highspy.HighsModelStatus.kOptimal
assert highs.getObjectiveValue() == -1
print('standalone HiGHS optimal', highs.version())
""")
