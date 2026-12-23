"""Mechanical 1:1 jaw coupling of each B601's single-motor gripper."""


def install(stage):
    from pxr import UsdPhysics, PhysxSchema
    joints={p.GetName():p for p in stage.Traverse() if p.IsA(UsdPhysics.PrismaticJoint)}
    for side in ('left','right'):
        leader=joints[side+'_gripper_joint1'];follower=joints[side+'_gripper_joint2']
        # PhysX uses rotX as the schema instance even for a single-DOF
        # prismatic joint (see the SDK's MimicJointDemo).
        mimic=PhysxSchema.PhysxMimicJointAPI.Apply(follower,UsdPhysics.Tokens.rotX)
        mimic.CreateReferenceJointRel().SetTargets([leader.GetPath()])
        mimic.CreateReferenceJointAxisAttr(UsdPhysics.Tokens.rotX)
        # q2 + gearing*q1 + offset = 0, so equal rail travel uses -1.
        mimic.CreateGearingAttr(-1.)
        mimic.CreateOffsetAttr(0.)
