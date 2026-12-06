import type { ReplayEvent, SessionPosition } from '../../api/teachingTypes'
import type { DeckSlide } from '../deck/types'
import { parseServerFrame, type ServerFrame } from './protocol'
export interface ReplaySnapshot {
  slide:DeckSlide|null;slideIndex:number;slideCount:number;caption:string;hidden:string[];revealed:string[];anchor:string|null
  position:SessionPosition|null;transcript:Array<{who:string;text:string}>
  audio:{frame:Extract<ServerFrame,{kind:'audio'}>;offset_ms:number}|null
}
export function emptyReplay():ReplaySnapshot{return{slide:null,slideIndex:0,slideCount:0,caption:'',hidden:[],revealed:[],anchor:null,position:null,transcript:[],audio:null}}
function append(state:ReplaySnapshot,who:string,text:string){if(!text?.trim())return;const last=state.transcript.at(-1);if(last?.who!==who||last.text!==text)state.transcript.push({who,text})}
export function applyReplayEvent(state:ReplaySnapshot,event:ReplayEvent){
  const payload=event.payload && typeof event.payload==='object' ? event.payload : {}
  const wrapped=payload.frame && typeof payload.frame==='object' ? payload.frame : payload
  const frame=parseServerFrame({kind:event.kind,...wrapped})
  if(!frame)return
  switch(frame.kind){
    case 'page':state.caption='';state.slide={...frame.slide,media_base:frame.media_base ?? frame.slide?.media_base};state.slideIndex=frame.slide_index ?? frame.slide?.index ?? 0;state.slideCount=frame.slide_count ?? state.slideCount;state.hidden=[...(frame.slide?.reveal ?? [])];state.revealed=[];state.anchor=null;break
    case 'segment_start':{
      state.caption=frame.text;state.anchor=null
      const revealed=new Set(state.revealed)
      for(const op of frame.ops ?? []){const targets=op.targets?.length?op.targets:op.target?[op.target]:[];if(op.op==='reveal'||op.op==='step')targets.forEach(t=>revealed.add(t));if(op.op==='hide')targets.forEach(t=>revealed.delete(t));if(['highlight','focus','point'].includes(op.op)&&targets.length)state.anchor=targets[0]!;if(['clear','unfocus'].includes(op.op))state.anchor=null}
      if(frame.marker?.element_id)state.anchor=frame.marker.element_id
      state.revealed=[...revealed];break
    }
    case 'segment_end':append(state,'老师',frame.text);break
    case 'transcript':append(state,frame.speaker==='student'||frame.speaker==='你'?'你':'老师',frame.text);break
    case 'notify':append(state,'提示',frame.text);break
    case 'state':if(frame.position){state.position=frame.position;state.slideIndex=frame.position.slide}break
    case 'audio':state.audio={frame,offset_ms:event.offset_ms};break
    case 'recap':state.caption='';break
  }
}
export function replayAt(events:ReplayEvent[],position:number):ReplaySnapshot{const snapshot=emptyReplay();for(const event of events){if(event.offset_ms>position)break;applyReplayEvent(snapshot,event)}return snapshot}
