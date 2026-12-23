import json, os
F={r['id']:r for r in json.load(open(os.environ['STUDY_DIR']+'/features.json'))}
D3=[b for b,r in F.items() if r['conns']>=30]
ML=['ml:'+x for x in ['TLPHnodeV2_TLPHnodeV2','Radar-System_fmcw_radar','arf154_arf154','icehat_icehat','ourglass_watch-v4','rxadc_14_rxadc_14','newer-motor-controllers_stm32f407riser','TinyTracker_ub-minimal','kitspace_USB-C-Screen-Adapter','f4fc_f4fc','1Bitsy_1bitsy','beer-gauge_beer-gauge','pocketbone-kicad_pocketbone-kicad','sbc_sbc']]
