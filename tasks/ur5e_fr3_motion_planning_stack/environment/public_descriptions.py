"""Keep installed interface descriptions independent of evaluation machinery."""
import json


def neutralize_descriptions(input_root):
    schema_path = input_root / 'schemas/controller_config.schema.json'
    schema = json.loads(schema_path.read_text())
    schema['title'] = 'Stage 2 controller configuration'
    schema['properties']['extra']['description'] = 'Optional free-form configuration notes'
    schema_path.write_text(json.dumps(schema, indent=1) + '\n')
    for planner in ('astar', 'rrt'):
        path = input_root / f'examples/plan_request_api_{planner}_example.json'
        example = json.loads(path.read_text())
        example['note'] = 'planner_api.plan(request, checker): the caller supplies the checker object'
        path.write_text(json.dumps(example, indent=1) + '\n')
