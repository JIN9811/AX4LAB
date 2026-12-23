# Vision review and same-run retry

## Identify the last observation

In **Live → Vision**, compare the run, specimen, camera key, timestamp and verdict with the [workcell](../concepts/workcell.md). A preview may appear while review is pending.

- **Supplied specimen** waits at Vision after the empty bed reaches its stop. Confirm the placement and hands-clear prompt there only for the matching physical state. **Resume** cannot acknowledge placement.
- **ActiveCam** inspects pickup. With an RS task, the saved task owns the observation step. A second, unrelated capture can describe a different pose.
- **Verification 1** concerns placement. **Verification 2** concerns clearance. Read the result and the corresponding transfer or removal record before deciding whether another specimen can enter.

## Match the evidence

Vision decision references are restricted to the reviewed `vision-role` Wiki page.
The retrieval query describes the current inspection contract, not the overall
experiment/BO goal. References remain background information, not frame evidence
or permission to introduce new acceptance criteria.

For same-capture raw/annotated image review, code checks original raster bounds,
finite ordered coordinates and center/bounding-box consistency. It supplies
normalized positions to the model. The model checks visible target/box agreement
without estimating exact pixels from its image representation. Numeric validity
does not establish detection correctness or override visual rejection. Existing
ROI, identity, freshness, clearance and physical-safety gates remain in force.

## Operator-requested retry

The [Vision recovery handler](../../runtime/app/vision_review_recovery.py) validates a narrow retry when an inactive run
has verified same-cycle printer completion and an archived failed ActiveCam
image review. It rejects safety latches, scope changes and any same-cycle
downstream manipulation/equipment/analysis/BO execution. The prepared retry binds the failed `VISION_REVIEW_REQUIRED` decision at `active_cam / image_review` to its archived result and SHA-256. Missing or replaced evidence blocks the retry.

The existing Resume control then checks the PLC interlock and starts the shared
tail at Vision with a fresh capture. It does not upload, print or eject again,
and does not treat the archived picture as current evidence. On successful
recovery, the existing configured cycle series continues; this image-review
retry does not impose a new one-cycle cap. Check the flags of a [printer checkpoint](printer_wait_recovery.md) and the separate one-cycle boundary of [Equipment selection recovery](equipment_selection_recovery.md).
An unresolved owner failure is reported as `needs_attention`, not successful
cycle completion. Original failed attempts remain in the runtime archive.
