"""Static scene support maintenance only; no motor or action clients."""
import copy
from types import SimpleNamespace as NS
import unittest
import numpy as np
from moveit_msgs.msg import AllowedCollisionMatrix, AllowedCollisionEntry, CollisionObject
from scale_scene import ScaleScene, allow_table_support


class ImmediateClient:
    def __init__(self, result):
        self.result = result
        self.requests = []

    def service_is_ready(self):
        return True

    def call_async(self, request):
        self.requests.append(request)
        return NS(add_done_callback=lambda fn: fn(NS(result=lambda: self.result)))


class ScaleSupportTest(unittest.TestCase):
    def node(self, matrix):
        query = ImmediateClient(NS(scene=NS(allowed_collision_matrix=matrix,
            world=NS(collision_objects=[CollisionObject(id='cas_scale_body'), CollisionObject(id='cas_scale_pan')]))))
        apply = ImmediateClient(NS(success=True))
        return NS(pending=False, applied=0, revision=0, last_check=0.,
                  target=np.eye(4), source='test', detection_request_id=None,
                  apply=apply, query=query,
                  get_logger=lambda: NS(info=lambda _: None, error=lambda e: self.fail(e)),
                  publish=lambda *args: self.fail('Unchanged geometry must not be republished'),
                  scene=lambda *args: self.fail('Unchanged geometry must not be rebuilt'))

    def test_lost_support_is_restored_without_replacing_geometry(self):
        matrix=AllowedCollisionMatrix(entry_names=['table_top', 'left_link5'],
            entry_values=[AllowedCollisionEntry(enabled=[False, False]), AllowedCollisionEntry(enabled=[False, False])])
        before=copy.deepcopy(matrix)
        node=self.node(matrix)
        ScaleScene.tick(node)
        self.assertEqual(len(node.apply.requests), 1)
        scene=node.apply.requests[0].scene
        self.assertEqual(scene.world.collision_objects, [])
        result=scene.allowed_collision_matrix
        a,b=[result.entry_names.index(x) for x in ['table_top','cas_scale_body']]
        self.assertTrue(result.entry_values[a].enabled[b])
        self.assertFalse(result.entry_values[a].enabled[result.entry_names.index('left_link5')])
        self.assertEqual(matrix,before)

    def test_existing_support_only_queries_and_does_not_write(self):
        node=self.node(allow_table_support(AllowedCollisionMatrix()))
        ScaleScene.tick(node)
        self.assertEqual(len(node.query.requests),1)
        self.assertEqual(node.apply.requests,[])
        self.assertFalse(node.pending)
        ScaleScene.tick(node)
        self.assertEqual(len(node.query.requests),1)


if __name__=='__main__':
    unittest.main()
