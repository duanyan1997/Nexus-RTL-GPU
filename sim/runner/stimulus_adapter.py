"""Infer actual Nexus ports and encode the public cycle-call input shape."""
from case_contract import NAME, RESERVED, cut_map_timeout, reference_run_timeout
from observable_bits import validate_row
from ports import type_layout, output_layouts
from case_contract import CLAIM


def control(value, context):
    if type(value) not in (int,bool) or int(value) not in (0,1):raise ValueError(context+' must be 0/1 or bool')
    return int(value)


def fields(value, expected, context):
    if not isinstance(value,dict) or set(value)!=set(expected):raise ValueError(context+' fields differ')
    return value


def derive_case(declaration, frames, request):
    from nexus.simulation.codec import encode_value
    layouts={'reset':dict(kind='bits',width=1)}
    outputs=output_layouts(declaration)
    def put(name,layout):
        if name in layouts or name in outputs or name in RESERVED or not NAME.fullmatch(name):
            raise ValueError('expanded Nexus input/output collision: '+name)
        layouts[name]=layout
    for port in declaration.inputs:
        if port.contract=='stream':put(port.name,type_layout(port.type))
        elif port.contract=='event':
            valid,ready=port.name+'_valid',port.name+'_ready'
            control_layout=dict(kind='bits',width=1)
            if port.type is None:
                control_layout['ready_port']=ready
            else:
                payload=type_layout(port.type)
                put(port.name,dict(kind='event',width=payload['width'],valid_port=valid,ready_port=ready,payload=payload))
            put(valid,control_layout)
        else:raise ValueError('unsupported Nexus input contract')
    for port in declaration.outputs:
        if port.contract=='event':put(port.name+'_ready',dict(kind='bits',width=1))
    if not outputs or any(n in RESERVED or n=='reset' or not NAME.fullmatch(n) for n in outputs):
        raise ValueError('missing/reserved Nexus outputs')
    frames=list(frames);target=request['target_cycles']
    if type(target) is not int or target<=0 or len(frames)<target+2:raise ValueError('positive target and two explicit drain frames required')
    logical={p.name for p in declaration.inputs}|{p.name for p in declaration.outputs if p.contract=='event'}
    encoded=[];choices=[]
    for cycle,frame in enumerate(frames):
        if not isinstance(frame,dict) or set(frame)-{'reset'}!=logical:raise ValueError('complete logical stimulus inputs required')
        row=dict(reset=control(frame.get('reset',False),'reset'))
        for port in declaration.inputs:
            value=frame[port.name]
            if port.contract=='event':
                event=fields(value,('valid','payload'),'Event input '+port.name)
                flag=control(event['valid'],'Event.valid');row[port.name+'_valid']=flag
                if port.type is None:
                    if event['payload'] is not None:raise ValueError(f'Event notification {port.name} payload must be None')
                    continue
                if not flag:
                    if event['payload'] is not None:raise ValueError('inactive Event payload must be None')
                    row[port.name]='x'*layouts[port.name]['width'];continue
                value=event['payload']
            row[port.name]=encode_value(value,port.type)
        for port in declaration.outputs:
            if port.contract=='event':
                event=fields(frame[port.name],('ready',),'Event output '+port.name)
                row[port.name+'_ready']=control(event['ready'],'Event.ready')
        decoded,masks=validate_row(row,layouts)
        for name,(value,known) in decoded.items():
            width=layouts[name]['width'];unknown=((1<<width)-1)^known
            if unknown:
                # validate_row has already proved all these bits are inactive.
                if unknown&masks[name]:raise ValueError('unknown defined input')
                choices.append(dict(cycle=cycle,port=name,width=width,unknown_mask=unknown,
                    concrete_bits=0,source='TYPE_DERIVED_INACTIVE_INPUT_PAYLOAD'))
        encoded.append({n:v for n,(v,_) in decoded.items()})
    warmup=request.get('reset_warmup',True)
    if type(warmup) is not bool or (warmup and encoded[0]['reset']!=1):raise ValueError('reset warmup requires initial reset=1')
    registered=request.get('registered_outputs',[])
    if not isinstance(registered,list) or len(registered)!=len(set(registered)) or any(n not in outputs for n in registered):
        raise ValueError('invalid registered outputs')
    case=dict(profile='stimulus',top=declaration.name,inputs={n:l['width'] for n,l in layouts.items()},
        outputs={n:l['width'] for n,l in outputs.items()},frames=encoded,target_cycles=target,
        # Presence fixes PRE/POST scheduling before reference capture; not an oracle.
        expected_pre=[],output_layouts=outputs,typed_trace_version=1,trace_radix=2,pre_sample_phase=12,
        observation='POST_EDGE_SETTLED',reset_warmup=warmup,registered_outputs=registered,
        cut_map_timeout_seconds=cut_map_timeout(request),validation_claim=CLAIM,
        reference_pending=True,input_layouts=layouts)
    if 'reference_run_timeout_seconds' in request:
        case['reference_run_timeout_seconds']=reference_run_timeout(request)
    return case,choices


def audit_input_protocol(case, before):
    """Check legal concrete Event drives using raw PRE ready, including reset abort."""
    if len(before)!=len(case['frames']):raise ValueError('complete source PRE required for Event input audit')
    for name,layout in case['input_layouts'].items():
        if 'ready_port' not in layout:continue
        valid=layout.get('valid_port',name);ready=layout['ready_port']
        for cycle in range(1,len(before)):
            previous=case['frames'][cycle-1];current=case['frames'][cycle]
            if previous['reset'] or current['reset']:continue
            flag=before[cycle-1][ready]
            if type(flag) is not int or flag not in (0,1):raise ValueError('unknown Event ready')
            if previous[valid] and not flag and (current[valid]!=previous[valid] or current[name]!=previous[name]):
                channel=name if layout['kind']=='event' else name.removesuffix('_valid')
                raise ValueError(f'Event input {channel} changed before ready at c{cycle}')
