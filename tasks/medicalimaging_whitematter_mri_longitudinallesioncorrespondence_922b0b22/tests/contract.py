from collections import OrderedDict
from decimal import Decimal, DecimalException

TASK = 'MEDSEG-QC-050'
VERSION = '5.12.4'
CASE = 'P7'
LABELS = {1: 'BaselineOnlyVoxel', 2: 'SharedVoxel', 3: 'FollowupOnlyVoxel'}
VISITS = ('Baseline', 'Followup')
VOLUME_NAMES = ('BaselineFLAIR', 'BaselineT1', 'BaselineT2', 'FollowupFLAIR', 'FollowupT1', 'FollowupT2')
VOLUME_FILES = ('baseline_flair.nii.gz', 'baseline_t1.nii.gz', 'baseline_t2.nii.gz',
                'followup_flair.nii.gz', 'followup_t1.nii.gz', 'followup_t2.nii.gz')
FILES = ('scene.mrb', 'final.seg.nrrd', 'final_labels.nii.gz', 'measurements.csv',
         'qc_report.json', 'provenance.json', 'lesion_correspondence.csv')
MEASUREMENT_COLUMNS = ('visit', 'component_id', 'voxel_count', 'volume_ml', 'mean_flair', 'mean_t1',
                       'mean_t2', 'centroid_r_mm', 'centroid_a_mm', 'centroid_s_mm')
CORRESPONDENCE_COLUMNS = ('group_id', 'group_type', 'baseline_component_id', 'followup_component_id',
                          'overlap_voxel_count', 'overlap_fraction_smaller', 'dice')
GROUP_TYPES = ('OneToOne', 'Split', 'Merge', 'Complex', 'BaselineUnmatched', 'FollowupUnmatched')
WEIGHTS = OrderedDict(baseline_dice=10, followup_dice=10, baseline_boundary=6, followup_boundary=6,
                      baseline_detection=8, followup_detection=8, temporal_links=16,
                      temporal_isolates=16, grid=4, scene=7, editable_seg=4, reports=5)


def volume_matches(actual, expected):
    # Compare decimal bounds directly so a value exactly at either endpoint passes.
    try:
        value = Decimal(str(actual))
        center = Decimal(str(expected))
        tolerance = Decimal('0.00001')
        return value.is_finite() and center.is_finite() and center - tolerance <= value <= center + tolerance
    except DecimalException:
        return False
