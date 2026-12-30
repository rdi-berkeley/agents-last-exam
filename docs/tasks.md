# ALE v1.5 tasks

113 tasks across 13 fields. Fields are provisional. Tasks marked "yes" under LLM judge need [judge settings](llm-judge.md). The full manifest is [metadata/tasks.csv](../metadata/tasks.csv).

## Agriculture and environment (1)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Acoustic barrier noise and clearance audit](../tasks/acoustic_barrier_noise_clearance_audit_01_0a521f27/instruction.md) | 2 | 8 GiB | 2.5 h | none | no |

## Business and finance (3)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Annual report retrieval and extraction for 300 A-share companies](../tasks/business_finance-ar_full_300/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [Consistency audit of Chinese share-transfer filings](../tasks/business_finance-legal_ma_consistency_audit_01/instruction.md) | 4 | 15 GiB | 5 h | none | yes |
| [Odoo end-to-end supply-chain workflow completion](../tasks/business_finance-odoo/instruction.md) | 4 | 15 GiB | 5 h | none | no |

## Computing and mathematics (7)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Competitive programming test generation](../tasks/computing_math-cp_test_gen_1/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [DanceTrack broadcast multi-object tracking](../tasks/dancetrack_broadcast_mot_1/instruction.md) | 4 | 8 GiB | 6 h | none | no |
| [Formally verified paired substitution](../tasks/formally_verified_paired_substitution_01/instruction.md) | 4 | 16 GiB | 4 h | none | yes |
| [Legacy education database reconstruction](../tasks/edu_legacy_db_reconstruction_01_6def2d81/instruction.md) | 4 | 8 GiB | 4 h | none | yes |
| [Long video to computer-use action sequence](../tasks/long_video_to_cua_batch_01/instruction.md) | 4 | 32 GiB | 6 h | none | yes |
| [New season scheduling for a synthetic league](../tasks/synthetic_league_new_season_instance_1_rebuild_20260923/instruction.md) | 8 | 16 GiB | 5 h | none | no |
| [Synthetic causal structure inference](../tasks/computing_math-synthetic_causal_structure_inference/instruction.md) | 4 | 15 GiB | 5 h | none | no |

## Education and information (5)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Archaeological sherd join review in ImageJ](../tasks/imagej_archaeological_sherd_join_review_4474c3b4/instruction.md) | 4 | 8 GiB | 2 h | none | no |
| [Attribution of fragmented AI passages in PISA responses](../tasks/pisa_fragmented_ai_passage_attribution_20_v1/instruction.md) | 2 | 4 GiB | 1 h | none | no |
| [Chinese cursive script transcription](../tasks/chinese_caoshu_transcription_instance_1/instruction.md) | 1 | 2 GiB | 0.3 h | none | no |
| [Name reading in early modern English secretary hand](../tasks/secretary_hand_name_reading/instruction.md) | 4 | 8 GiB | 2 h | none | no |
| [Wu Chinese speech to Mandarin transcription](../tasks/wu_to_mandarin_transcription/instruction.md) | 4 | 8 GiB | 2 h | none | yes |

## Engineering (34)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [3D building model from 2D architectural drawings](../tasks/engineering-2d_drawings_to_3d_building_model/instruction.md) | 4 | 15 GiB | 5 h | none | yes |
| [Articulated vehicle navigation and dispatch in SMAC](../tasks/trace_r03_smac_01_70ef5530/instruction.md) | 8 | 16 GiB | 6 h | none | no |
| [B2 servo power recovery](../tasks/s41_b2_servo_power_recovery_04451f6c/instruction.md) | 4 | 12 GiB | 3 h | open | yes |
| [Balance car schematic and four-layer PCB](../tasks/aokee_lite_balance_car_sch_pcb_4layer_1659138f/instruction.md) | 4 | 8 GiB | 6 h | open | yes |
| [Bimanual closed-chain regrasp and transport](../tasks/bimanual_closed_chain_regrasp_transport/instruction.md) | 8 | 30 GiB | 0.5 h | none | no |
| [CFD simulation of a cylinder wake](../tasks/cfd_cylinder_wake_instance_1/instruction.md) | 8 | 16 GiB | 1.1 h | none | yes |
| [Composite duct mandrel extraction](../tasks/composite_duct_mandrel_extraction_1/instruction.md) | 2 | 8 GiB | 4 h | none | no |
| [Concrete crack and spall reinspection register in ImageJ](../tasks/imagej_concrete_crack_and_spall_reinspection_register_30bfde29/instruction.md) | 4 | 8 GiB | 2 h | none | yes |
| [DHT11 and SHT11 temperature and humidity controller](../tasks/dht11_sht11_temp_humidity_controller_01_30348672/instruction.md) | 4 | 8 GiB | 3 h | open | yes |
| [HVAC operations across randomized buildings](../tasks/hvac_operations_randomized_buildings_instance_1/instruction.md) | 2 | 8 GiB | 12 h | none | no |
| [HVAC operations in a known building](../tasks/hvac_operations_known_building_instance_1/instruction.md) | 2 | 8 GiB | 4 h | none | no |
| [Hub recognition failure on a gripper core board](../tasks/s13_gripper_core_board_hub_recognition_failure_4875db33/instruction.md) | 2 | 4 GiB | 1.5 h | open | yes |
| [Inner support elevation optimization for a pit-in-pit excavation](../tasks/engineering-inner_support_elevation_optimization/instruction.md) | 8 | 30 GiB | 5 h | none | yes |
| [Intermittent power and synchronization loss diagnosis](../tasks/s39_intermittent_power_and_synchronization_loss_dba0014e/instruction.md) | 4 | 8 GiB | 0.7 h | open | yes |
| [Intermittent servo power loss diagnosis](../tasks/s20_intermittent_servo_power_loss_d4573cb3/instruction.md) | 4 | 8 GiB | 2 h | open | yes |
| [Kijfhoek track section inventory in QGIS](../tasks/qgis_kijfhoek_track_section_inventory_b8ba298e/instruction.md) | 4 | 8 GiB | 4 h | none | no |
| [Multi-robot convoy navigation](../tasks/multi_robot_convoy_navigation_2/instruction.md) | 8 | 16 GiB | 6 h | none | yes |
| [OpenROAD sky130 ibex place-and-route signoff](../tasks/engineering-openroad_sky130_ibex_pnr_signoff/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [P&ID digitization: APR1400 shutdown cooling system](../tasks/pnid_digitization_scs_apr1400/instruction.md) | 2 | 8 GiB | 36 h | none | no |
| [P&ID digitization: Davis-Besse auxiliary feedwater system](../tasks/pnid_digitization_afw_davis_besse_reliability_report_p5/instruction.md) | 4 | 8 GiB | 36 h | none | no |
| [P&ID digitization: Vogtle auxiliary feedwater system](../tasks/pnid_digitization_afw_vogtle/instruction.md) | 4 | 8 GiB | 36 h | none | no |
| [Product acceptance and fulfillment decisions after a seven-axis robot incident](../tasks/cn_task_ff532a6d/instruction.md) | 2 | 8 GiB | 4 h | none | yes |
| [Qwen3.5 decoder from RTL to GDS](../tasks/qwen35_decoder_rtl_to_gds_instance_1/instruction.md) | 8 | 32 GiB | 12 h | none | no |
| [ROS 2 building survey](../tasks/ros2_building_survey_instance_1_v4/instruction.md) | 16 | 32 GiB | 8 h | none | no |
| [Rebar cage fabrication briefing for concrete pipe segments](../tasks/cn_task_51aad4f0/instruction.md) | 2 | 8 GiB | 3 h | none | yes |
| [SKY130 switched-capacitor programmable gain amplifier across PVT corners](../tasks/sc_pga_ota_sky130_40msps_pvt/instruction.md) | 4 | 8 GiB | 2 h | none | no |
| [Solar easement shading clearance audit](../tasks/solar_easement_shading_clearance_audit_01_ef61e7be/instruction.md) | 4 | 8 GiB | 3 h | none | no |
| [Three-stage OTA sizing across PVT corners](../tasks/ota3_nmcnr_pvt_sizing/instruction.md) | 4 | 8 GiB | 2 h | none | yes |
| [Twisted stitch swatch to knitting machine program](../tasks/twisted_stitch_swatch_to_machine_program/instruction.md) | 4 | 8 GiB | 2 h | none | no |
| [Two-board I/O assembly service failures](../tasks/s24_two_board_i_o_assembly_service_failures_4c4f569a/instruction.md) | 4 | 8 GiB | 2 h | open | yes |
| [UR5e and FR3 motion planning stack](../tasks/ur5e_fr3_motion_planning_stack/instruction.md) | 4 | 12 GiB | 2 h | none | yes |
| [Village location from a satellite image](../tasks/village_location_from_satellite_image/instruction.md) | 2 | 4 GiB | 1 h | open | no |
| [Water intake head rib plate lofting](../tasks/cn_task_82a33525/instruction.md) | 4 | 8 GiB | 4 h | none | yes |
| [Well log digitizing](../tasks/well_log_digitizing_1/instruction.md) | 4 | 16 GiB | 2 h | none | no |

## Health and medicine (18)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Airway and esophagus separation quality control on cervicothoracic CT](../tasks/medicalimaging_cervicothoracicviscera_ct_aerodigestiveseparationqc_4f09289c/instruction.md) | 4 | 12 GiB | 2 h | none | no |
| [Bilateral gluteal muscle compartment quality control on CT](../tasks/medicalimaging_glutealmuscles_ct_bilateralcompartmentqc_a8feae9f/instruction.md) | 4 | 12 GiB | 4 h | none | no |
| [Breast H&E cell typing and neighborhood atlas from given nuclei](../tasks/cn_013_h_e_8d196ffa/instruction.md) | 4 | 8 GiB | 2 h | none | no |
| [Central venous confluence quality control on chest CT](../tasks/medicalimaging_thoracicveins_ct_centralvenousconfluenceqc_e4a1d042/instruction.md) | 2 | 8 GiB | 3 h | none | no |
| [Colon loop extent and gas burden on CT](../tasks/medicalimaging_colonicbowel_ct_loopextentandgasburden_812d277e/instruction.md) | 4 | 16 GiB | 2.5 h | none | no |
| [FluSight — Offline influenza hospitalization forecast](../tasks/health_medicine-flusight_offline_hosp_forecast_2024_12_14/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [Gallbladder bed and duodenal proximity on CT](../tasks/medicalimaging_hepatobiliaryregion_ct_gallbladderbedandduodenalproximity_634abf99/instruction.md) | 2 | 8 GiB | 2 h | none | no |
| [H&E nucleus classification from PromptNucSeg masks](../tasks/he_nucleus_classify_promptnucseg_masks/instruction.md) | 4 | 16 GiB | 8 h | none | no |
| [Limited-angle CT reconstruction with diffusion posterior sampling](../tasks/health_medicine-limited_angle_ct_dps_reconstruction/instruction.md) | 16 | 60 GiB | 5 h | none | no |
| [Longitudinal white matter lesion correspondence on MRI](../tasks/medicalimaging_whitematter_mri_longitudinallesioncorrespondence_922b0b22/instruction.md) | 2 | 8 GiB | 2 h | none | yes |
| [Lumbar disc native thickness profile audit on MRI](../tasks/medicalimaging_lumbardiscs_mri_nativethicknessprofileaudit_81ef6d89/instruction.md) | 2 | 16 GiB | 2 h | none | yes |
| [Lumbar muscle slice composition audit on CT](../tasks/medicalimaging_lumbarmuscles_ct_landmarkslicecompositionaudit_024a4c34/instruction.md) | 4 | 16 GiB | 2 h | none | yes |
| [Pancreas and vessel interface audit in the splenoportal region on CT](../tasks/medicalimaging_splenoportalregion_ct_pancreaticvesselinterfaceaudit_5beb1d86/instruction.md) | 4 | 16 GiB | 2 h | none | no |
| [Prostate zonal audit along the urethral corridor on MRI](../tasks/medicalimaging_prostate_mri_urethralcorridorzonalaudit_51b20fb7/instruction.md) | 4 | 8 GiB | 2 h | none | no |
| [Right lung lobar fissure interface mapping on CT](../tasks/medicalimaging_rightlung_ct_lobarfissureinterfacemapping_04cd7281/instruction.md) | 4 | 16 GiB | 2 h | none | yes |
| [SimGlucose — Safe basal glucose control](../tasks/health_medicine-simglucose_safe_basal_control_instance_1/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [Torso lesion metabolic burden by compartment on PET/CT](../tasks/medicalimaging_torsolesions_petct_compartmentmetabolicburden_ceb13458/instruction.md) | 4 | 16 GiB | 2 h | none | yes |
| [Whole-slide pathology image navigation](../tasks/pathwsi_navigation_instance_1/instruction.md) | 4 | 8 GiB | 2 h | none | no |

## Legal (1)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [AGORA AI governance document classification](../tasks/legal-agora_governance_classify_instance_1/instruction.md) | 2 | 4 GiB | 5 h | none | yes |

## Life sciences (15)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Barrel architecture of a pore-forming toxin](../tasks/characterize_pore_forming_toxin_barrel_architecture/instruction.md) | 1 | 2 GiB | 0.5 h | none | no |
| [CTMC cell tracking and mitosis detection](../tasks/ctmc_cell_tracking_mitosis_1/instruction.md) | 8 | 16 GiB | 4 h | none | no |
| [Chromatin depth distribution audit in the nucleus on FIB-SEM](../tasks/volumeelectronmicroscopy_chromatin_fibsem_nucleardepthdistributionaudit_38346693/instruction.md) | 4 | 12 GiB | 1 h | none | no |
| [Endolysosomal compartment identity audit on FIB-SEM](../tasks/volumeelectronmicroscopy_endolysosomalsystem_fibsem_compartmentidentityaudit_2eadf502/instruction.md) | 4 | 16 GiB | 1.5 h | none | yes |
| [Golgi membrane and lumen interface audit on FIB-SEM](../tasks/volumeelectronmicroscopy_golgi_fibsem_membranelumeninterfaceaudit_1cf696e3/instruction.md) | 4 | 8 GiB | 1.7 h | none | no |
| [Greenland halibut otolith calibration review in ImageJ](../tasks/imagej_greenland_halibut_otolith_calibration_review_b8761503/instruction.md) | 2 | 4 GiB | 3 h | none | no |
| [Kidney organelle proximity mapping on FIB-SEM](../tasks/volumeelectronmicroscopy_kidney_fibsem_organelleproximitymapping_b46c65ac/instruction.md) | 4 | 8 GiB | 1.5 h | none | no |
| [Liver nuclear envelope pore census on FIB-SEM](../tasks/volumeelectronmicroscopy_liver_fibsem_nuclearenvelopeporecensus_4c97b34b/instruction.md) | 4 | 16 GiB | 2 h | none | no |
| [Low-memory 3D nuclei segmentation](../tasks/bioimage_3d_nuclei_lowmem_volume_v2/instruction.md) | 4 | 2 GiB | 4 h | none | no |
| [Lumen continuity audit of endoplasmic reticulum exit sites on FIB-SEM](../tasks/volumeelectronmicroscopy_endoplasmicreticulumexitsite_fibsem_lumencontinuityaudit_8e3608ea/instruction.md) | 4 | 16 GiB | 1.7 h | none | no |
| [MERFISH image decoding and segmentation](../tasks/life_sciences-merfish_image_decoding_segmentation_1/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [Mitochondrial lumen access reconstruction on FIB-SEM](../tasks/volumeelectronmicroscopy_mitochondrialcompartments_fibsem_lumenaccessreconstruction_5e679bb8/instruction.md) | 8 | 24 GiB | 1.5 h | none | yes |
| [Mushroom taxonomy in MeshLab](../tasks/mushroom_taxonomy_meshlab_instance_1/instruction.md) | 4 | 8 GiB | 3 h | open | yes |
| [Optic nerve fiber g-ratio audit on TEM](../tasks/electronmicroscopy_opticnerve_tem_nestedfibergratioaudit_0deab2a6/instruction.md) | 2 | 8 GiB | 3 h | none | yes |
| [Vimentin bundle coherence audit on FIB-SEM](../tasks/volumeelectronmicroscopy_vimentin_fibsem_bundlecoherenceaudit_4176f68b/instruction.md) | 4 | 16 GiB | 3 h | none | yes |

## Physical sciences (11)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Bimodal diffusion in polymer melts](../tasks/polymer_melt_bimodal_diffusion_9adb0159/instruction.md) | 16 | 16 GiB | 8 h | none | yes |
| [Earthquake catalogue parameter estimation](../tasks/earthquake_catalogue_parameters/instruction.md) | 3 | 10 GiB | 5 h | none | yes |
| [GW quasiparticle band gap of bulk silicon](../tasks/physical_sciences-computational_materials_science/instruction.md) | 8 | 30 GiB | 5 h | none | no |
| [Hokkaido landslide inventory in QGIS](../tasks/qgis_hokkaido_landslide_inventory_bd936805/instruction.md) | 2 | 4 GiB | 3.5 h | none | no |
| [Impurity phase identification in solid-state materials](../tasks/solid_state_impurity_phase_instance1/instruction.md) | 2 | 4 GiB | 1 h | none | no |
| [Ligand coordinating atom prediction](../tasks/ligand_catoms_instance1/instruction.md) | 2 | 4 GiB | 1 h | none | no |
| [Metallographic grain boundary review in ImageJ](../tasks/imagej_metallographic_grain_boundary_review_d1069329/instruction.md) | 2 | 4 GiB | 1.2 h | none | no |
| [Quartz grain fabric mapping in QGIS](../tasks/qgis_quartz_grain_fabric_mapping_31ada94d/instruction.md) | 4 | 8 GiB | 2.5 h | none | no |
| [Roda digital outcrop facies reconstruction](../tasks/roda_digital_outcrop_facies_reconstruction/instruction.md) | 8 | 6 GiB | 4 h | none | yes |
| [Water stability prediction for metal-organic frameworks](../tasks/mof_water_stability_ws24_instance1/instruction.md) | 4 | 8 GiB | 1 h | none | no |
| [Yang-Baxter holonomy of a frustrated spin triangle](../tasks/frustrated_spin_triangle_yang_baxter_holonomy_rebuild_20260923/instruction.md) | 4 | 16 GiB | 1 h | none | no |

## Psychology and neuroscience (1)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [HydroCel 256 electrode localization from head scans](../tasks/hydrocel256_electrode_localization_from_head_scans/instruction.md) | 4 | 16 GiB | 5 h | none | yes |

## Transport and safety (5)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Airport Part 77 and runway protection zone obstruction audit](../tasks/airport_part77_rpz_obstruction_audit_01_0feb535e/instruction.md) | 4 | 8 GiB | 2.5 h | none | no |
| [Fire apparatus aerial clearance audit](../tasks/fire_apparatus_aerial_clearance_audit_01_3dd89740/instruction.md) | 4 | 8 GiB | 2.5 h | none | no |
| [Highway interchange sight clearance audit](../tasks/highway_interchange_sight_clearance_audit_01_d7825a62/instruction.md) | 4 | 8 GiB | 2.5 h | none | no |
| [Pipeline high consequence area and potential impact radius audit](../tasks/pipeline_hca_pir_encroachment_audit_01_7b1174c0/instruction.md) | 2 | 8 GiB | 3 h | none | no |
| [Rail corridor AREMA clearance audit](../tasks/rail_corridor_arema_clearance_audit_01_c8152200/instruction.md) | 2 | 8 GiB | 3 h | none | no |

## Visual media (9)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Audio to MIDI transcription](../tasks/audio_to_midi_transcription/instruction.md) | 8 | 32 GiB | 48 h | none | no |
| [First-person shooter level reconstruction](../tasks/fps_level_reconstruction_2/instruction.md) | 4 | 16 GiB | 5 h | none | no |
| [Kerry kayak shot finishing in Blender](../tasks/blender_kerry_kayak_finishing_instance_1/instruction.md) | 4 | 8 GiB | 4 h | none | no |
| [Measure timestamps from audio](../tasks/audio_to_measure_timestamps/instruction.md) | 4 | 8 GiB | 4 h | open | yes |
| [Prepress production](../tasks/prepress_ultimate/instruction.md) | 4 | 8 GiB | 4 h | none | no |
| [Shot log and continuity report of a 1931 animation](../tasks/visual_media-video_storyboard_001/instruction.md) | 4 | 15 GiB | 5 h | none | yes |
| [Skeletal animation reproduction in Blender](../tasks/visual_media-skeletal_animation_reproduction/instruction.md) | 16 | 64 GiB | 5 h | none | yes |
| [UV unwrap and texture reproduction in Blender](../tasks/visual_media-uv_reproduction/instruction.md) | 8 | 30 GiB | 5 h | none | yes |
| [Video to voxel modeling](../tasks/video_to_voxel_modeling/instruction.md) | 4 | 8 GiB | 4 h | none | no |

## Other (3)

| Task | CPUs | Memory | Time limit | Network | LLM judge |
|:---|---:|---:|---:|:---|:---|
| [Aerobic gymnastics trio difficulty scoring](../tasks/other-aerobics_wc2026_portugal_trio_difficulty_scoring/instruction.md) | 4 | 15 GiB | 5 h | none | no |
| [Magic Tower floor-by-floor reference capture](../tasks/other-mota_exploration/instruction.md) | 8 | 32 GiB | 5 h | none | no |
| [Yo-yo trick identification from 17 clips](../tasks/yoyo_trick_identification_17clips_01/instruction.md) | 2 | 4 GiB | 0.5 h | none | no |
