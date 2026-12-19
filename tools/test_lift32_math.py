"""CPU differential/UBSan and exact replay tests. No Android device required."""
import argparse
import csv
import collections
import importlib.util
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]
AUDIT=next(p for p in [ROOT.parent/'cross_instr_math/work/lift32',Path('E:/static_recompilation/cross_instr_math/work/lift32')] if (p/'harness.py').is_file())
OUT=AUDIT/('lf/tests-'+ROOT.name)
sys.path.insert(0,str(AUDIT))
import harness
from fix_lift32_math import decode,codes_for,rewrite

def run(command):
    p=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace')
    print(p.stdout+p.stderr,flush=True)
    if p.returncode:raise RuntimeError(f'exit {p.returncode}: {command}')
    return p.stdout
def replay_tests():
    count=0
    forms=[]
    for m in ['div','idiv']:
        for r in ['al','ah','cl','ax','dx','cx','eax','edx','ecx','byte ptr [eax]','word ptr [edx]','dword ptr [edi]']:forms.append(f'{m} {r}')
    forms+=['imul cl','imul cx','imul ecx','imul ax, cx','imul eax, ecx','imul ax,cx,-7','imul eax,ecx,-7']
    forms+=['fist word ptr [edi]','fistp dword ptr [edi]','fistp qword ptr [edi]','fisttp qword ptr [edi]','fscale','fninit','fnstenv [edi]','fldenv [edi]','fnsave [edi]','frstor [edi]','pmaxsw mm0,mm1','punpcklwd xmm0,xmm1','punpckhwd xmm0,xmm0','packssdw xmm0,xmm1']
    forms+=['fadd st(0),st(1)','faddp st(1),st(0)','fsub st(1),st(0)','fsin','fsincos','fprem','fprem1','fptan','fyl2x','fchs']
    forms+=['fabs','fld st(0)','fld st(7)','fnclex']
    for asm in forms:
        new,olds=codes_for(asm,0x401000)
        for old in olds:
            for eol in ['\n','\r\n']:
                original='before();'+eol+'    '+old.replace('\n',eol+'    ')+eol+'after();'+eol
                verified={0x401000:bytes(decode(asm,0x401000).bytes)}
                repaired,_,n=rewrite(original,'synthetic',verified)
                assert repaired.startswith('before();'+eol) and repaired.endswith(eol+'after();'+eol)
                assert rewrite(repaired,'synthetic',verified)[2]==0
                if eol=='\r\n':assert '\n' not in repaired.replace('\r\n','')
                count+=1
    try:rewrite('hand_patch(); /* 0x00401000: div ecx */\n','unknown')
    except ValueError:count+=1
    else:raise AssertionError('unknown shape accepted')
    _,olds=codes_for('div ecx',0x401000)
    for bad in ['if (ready) { '+olds[0]+' }', 'keep(); '+olds[0], olds[0]+' keep();']:
        try:rewrite(bad,'guarded')
        except ValueError:count+=1
        else:raise AssertionError('guarded/shared-line shape accepted')
    for opcode in ['d930','d920','dd30','dd20']:
        for prefix in ['66','2e66','662e','6466','6664','6566','6665']:
            raw=bytes.fromhex(prefix+opcode)
            from fix_lift32_math import CS
            ins=next(CS.disasm(raw,0x401000))
            code,_=codes_for(ins.mnemonic+' '+ins.op_str,ins.address,bytes(ins.bytes))
            assert re.search(r'lift32_env\(ADDR\(.*\), 1, [01], [01], 0x00401000u\)',code),code
            count+=1
    from fix_lift32_math import plan_file
    fixture=OUT/'unannotated_legacy_fixture.c'
    fixture.write_text(re.sub(r'/\*.*?\*/','',olds[0],flags=re.S))
    try:plan_file(fixture)
    except ValueError:count+=1
    else:raise AssertionError('unannotated legacy division was skipped')
    fixture=OUT/'plain_fixture.c';fixture.write_text('int stable;\r\n')
    assert plan_file(fixture)[1:4]==(None,{},0);count+=1
    # Review: no environment operand width may be guessed from an annotation.
    for asm in ('fnstenv [eax]','fldenv [eax]','fnsave [eax]','frstor [eax]'):
        code,_=codes_for(asm,0x401000)
        try:rewrite(code,'no_image')
        except ValueError as e:assert 'verified image bytes' in str(e);count+=1
        else:raise AssertionError('environment accepted without instruction bytes')
    for bad in ('{ int32_t _r = (int32_t)(int16_t)LO16(eax) * (int16_t)LO16(ecx); }',
                'SET_LO16(eax, ( uint32_t ) ( ( int32_t ) LO16(eax) * ( int32_t ) LO16(ecx)));',
                '{ int32_t _r = (int32_t)(int16_t)LO16(eax)\n * (int16_t)LO16(ecx); }',
                'void_lift_trap(4198400u,"imul cx");',
                'void_lift_trap(guest_pc,"imul cx");',
                'lift32_divide(&eax,&edx,MEM32(edi),4,0,0x401000);',
                'lift32_imul(eax,MEM16(edi),16,&ov);',
                'lift32_fist_st0(_st[0],g_st_i64[0],64,cw,0);',
                '_mm[0]=mmx_punpcklwd(_mm[0],MEM64(edi));',
                'lift32_shadow_sign(1);',
                'lift32_env(ADDR(edi),0,0,1);'):
        try:rewrite(bad,'unannotated')
        except ValueError:count+=1
        else:raise AssertionError('legacy multiplication/trap was skipped')
    for mn in ('loope','loopne'):
        source=codes_for('imul eax,ecx',0x401000)[0]+'\n{ int _zc = (TEST_Z(_flag_a,_flag_b)); if (--ecx && _zc) goto L_00401000; } /* 0x00401003: '+mn+' 0x401000 */\n'
        try:rewrite(source,'dependent_loop')
        except ValueError as e:assert 'LOOPcc' in str(e);count+=1
        else:raise AssertionError('dependent LOOPcc silently accepted')
    assert rewrite('void_lift_trap ( 0x00401000u , "imul cx" );','spaced_trap')[2]>0;count+=1
    assert rewrite('void_lift_trap /* c */ (\n0x00401000u,\n"imul cx"\n);','commented_trap')[2]>0;count+=1
    fixture=OUT/'commented_trap.c';fixture.write_text('void_lift_trap /* c */ (0x00401000u, "imul cx");')
    assert plan_file(fixture)[3]>0;count+=1
    try:rewrite('void_lift_trap (0X401000u,"IMUL cx");','case_trap')
    except ValueError:count+=1
    else:raise AssertionError('noncanonical target trap skipped')
    old=codes_for('imul cx',0x401000)[1][0]
    old=re.sub(r'/\* 0x00401000: imul cx \*/','/*\n  0x00401000 : imul\t cx\n*/',old)
    assert rewrite(old,'annotation_whitespace')[2]>0;count+=1
    # Prefix-preserving replay from the actual decoded bytes, not reassembly.
    raw=bytes.fromhex('66d930');ins=next(CS.disasm(raw,0x401000))
    code,_=codes_for(ins.mnemonic+' '+ins.op_str,ins.address,raw)
    repaired,_,_=rewrite(f'void_lift_trap ( 0x00401000u , "{ins.mnemonic} {ins.op_str}" );','prefix',{0x401000:raw})
    assert ', 1, 0, 0,' in repaired;count+=1
    print('PASS replay',count,flush=True)
    count+=round2_replay_tests()
    return count

def round2_replay_tests():
    from fix_lift32_math import Lifter,CS
    count=0
    imul=codes_for('imul eax,ecx',0x401000)[0]
    lifter=Lifter(precise_sbb=True,precise_carry=True);lifter._flag_state=('cmp','_flag_a, _flag_b')
    sbb='\n'.join(lifter.lift_instruction(decode('sbb edx,edx',0x401003)))
    repaired,_,n=rewrite(imul+'\n'+sbb+'\n','sbb_consumer')
    assert n==1 and '_sc = recomp_carry(' in repaired and rewrite(repaired,'sbb_consumer')[2]==0;count+=1
    patched=imul+'\nif (0) { keep_disabled(); } SET_LO8(edx, (0) ? 1 : 0); /* 0x00401003: setb dl */\n'
    try:rewrite(patched,'hand_patch')
    except ValueError as e:assert 'complete IMUL consumer' in str(e);count+=1
    else:raise AssertionError('hand patch modified')
    for source in ['/*\nvoid_lift_trap(0x00401000u,"fnstenv [eax]");\n*/\n',
                   '// hidden \\\nvoid_lift_trap(0x00401000u,"fnstenv [eax]");\n',
                   '/\\\n* hidden\nvoid_lift_trap(0x00401000u,"fnstenv [eax]");\n*\\\n/\n']:
        assert rewrite(source,'commented',{0x401000:bytes.fromhex('d930')})==(source,{},0);count+=1
    for asm in ('comiss xmm0,xmm1','ucomiss xmm0,xmm1','comisd xmm0,xmm1','ucomisd xmm0,xmm1','test eax,eax','cmp eax,ecx'):
        ins=decode(asm,0x401003);l=Lifter();setter='\n'.join(l.lift_instruction(ins))
        loop='\n'.join(l.lift_instruction(decode('loope 0x401000',0x401008)))
        seq=imul+'\n'+setter+'\n'+loop+'\n'
        assert rewrite(seq,'flag_replacement')[2]==0;count+=1
    for asm in ('fld1','fadd st(0),st(1)','fxam','shl eax,0'):
        middle=codes_for(asm,0x401003)[0] if asm!='shl eax,0' else '\n'.join(Lifter().lift_instruction(decode(asm,0x401003)))
        seq=imul+'\n'+middle+'\nSET_LO8(edx, (0) ? 1 : 0); /* 0x00401008: setb dl */\n'
        assert 'recomp_cond_cf' in rewrite(seq,'flags_preserved')[0];count+=1
    for source in ('/* fnsave: FPU state is not a memory image here */',
                   '/* frstor: FPU state is not a memory image here */',
                   '_n /* split */ / _d;',
                   'MEM32(edi)=(int32_t)fp_to_int /* split */ (_st[0]);',
                   '_st[0] *= pow /* split */ (2.0,(double)(int) /* split */ _st[1]);'):
        try:rewrite(source,'legacy_tokens')
        except ValueError:count+=1
        else:raise AssertionError('legacy token/no-op skipped')
    import build_x86_incremental as win
    headers=win.project_headers([]);dependency=ROOT/'android/runtime/instruction_math.h'
    assert dependency in headers
    before={str(p):'original' for p in headers};after=dict(before);after[str(dependency)]='changed'
    assert win.fingerprint('source',before,'compiler',[])!=win.fingerprint('source',after,'compiler',[]);count+=1
    # Exact CheckedLifter AST, with the same decoded records used by generation.
    checked,_,_=harness.load_lifter(ROOT,OUT)
    l=checked();a=next(CS.disasm(bytes.fromhex('6766f730'),0x401000));l.lift_instruction(a)
    b=decode('pmuludq xmm0,xmmword ptr [edi]',0x401004)
    code='\n'.join(l.lift_instruction(b));assert 'xmm_ld(edi)' in code and '(uint16_t)' not in code;count+=1
    l=Lifter();l._flag_state=None
    from fix_lift32_math import consumer_templates
    jump=consumer_templates('jb 0x401000',0x401003,None)[0]
    wrapped=imul+'\n'+jump.replace('goto L_00401000;', '{ RECOMP_BACKEDGE(); goto L_00401000; }')+'\n'
    fixed,_,_=rewrite(wrapped,'wrapped_backedge');assert rewrite(fixed,'wrapped_backedge')[2]==0;count+=1
    for op in ('faddp','fsubp','fsubrp','fmulp','fdivp','fdivrp'):
        code,old=codes_for(op+' st(0)',0x401000)
        assert '_st[0] = _r; (void)fp_pop();' in code and 'g_st_i64[1]' not in code
        for prior in old:
            fixed,_,_=rewrite(prior+'\n','self_pop');assert fixed.strip()==code and rewrite(fixed,'self_pop')[2]==0;count+=1
        bodies={'faddp':'_st[{j}] += _v;', 'fsubp':'_st[{j}] -= _v;', 'fsubrp':'_st[{j}] = _v - _st[{j}];', 'fmulp':'_st[{j}] *= _v;', 'fdivp':'_st[{j}] = _st[{j}] / _v;', 'fdivrp':'_st[{j}] = _v / _st[{j}];'}
        for i in range(1,8):
            ins=decode(op+f' st({i})',0x401000);comment=f'/* 0x00401000: {ins.mnemonic} {ins.op_str} */'
            expected='{ g_st_i64['+str(i)+'] = 0; /* invalidate FILD shadow */ { double _v = fp_pop(); '+bodies[op].format(j=i-1)+' } '+comment+' }'
            assert codes_for(op+f' st({i})',0x401000)[0]==expected;count+=1
    print('PASS round2 replay',count,flush=True)
    return count

def review_regressions():
    from fix_lift32_math import Lifter,CS
    functions=['static uint32_t _flag_k,_flag_a,_flag_b,_cf;']
    for name,asm in [('odd_div','div dword ptr [edi]'),('odd_imul','imul cx,word ptr [edi]'),
                     ('fabs','fabs'),('fchs','fchs'),('duplicate','fld st(0)')]:
        code,_=codes_for(asm,0x401000);functions.append(f'static void emitted_review_{name}(void){{{code}}}')
    raw=bytes.fromhex('6766f730');ins=next(CS.disasm(raw,0x401000))
    code,_=codes_for(ins.mnemonic+' '+ins.op_str,ins.address,raw)
    assert '(uint16_t)(' in code
    from types import SimpleNamespace
    view=SimpleNamespace(**{key:getattr(ins,key) for key in ('mnemonic','op_str','operands','bytes','address','size')})
    assert '\n'.join(Lifter().lift_instruction(view))==code
    functions.append('static uint8_t review_addr_memory[0x20000];\n#undef ADDR\n#define ADDR(a) ((uintptr_t)(review_addr_memory+(uint32_t)(a)))\n'+
                     f'static void emitted_review_addr16(void){{{code}}}\n'+
                     '#undef ADDR\n#define ADDR(va) ((uintptr_t)(uint32_t)(va)+(uintptr_t)VOID_GUEST_BASE)\n')
    lifter=Lifter();test='\n'.join(lifter.lift_instruction(decode('test ebx,ebx',0x401000)))
    old=codes_for('imul eax,ecx',0x401002)[1][0]
    lifter._flag_state=('test','_flag_a, _flag_b')
    consumers='\n'.join('\n'.join(lifter.lift_instruction(decode(asm,pc))) for asm,pc in [('setb dl',0x401005),('seto bl',0x401008)])
    original=test+'\n'+old+'\n'+consumers+'\n'
    fixed,_,_=rewrite(original,'imul_consumer')
    assert fixed.count('recomp_cond_cf(')==2 and rewrite(fixed,'imul_consumer')[2]==0
    functions.append(f'static void emitted_review_flags(void){{{fixed}}}')
    asm='fadd st(0),st(1)';new,olds=codes_for(asm,0x401000)
    old=next(v for v in olds if v.startswith('g_st_i64'))
    guarded,_,_=rewrite('if (ready)\n    '+old+'\n','guarded')
    assert guarded.splitlines()[1].lstrip().startswith('{')
    functions.append('static void emitted_review_guard(unsigned ready){'+guarded+'}')
    for i in range(8):
        code,_=codes_for(f'fstp st({i})',0x401000)
        functions.append(f'static void emitted_r2_fstp_{i}(void){{{code}}}')
        functions.append(f'''static void native_r2_fstp_{i}(uint8_t *env,int64_t *q,uint16_t *sw){{
        __asm__ volatile("fninit; fld1; fstp %%st({i}); fnstenv (%0); fistpll (%1); fnstsw (%2); fninit"::"r"(env),"r"(q),"r"(sw):"memory","st");}}''')
    for name,asm in [('pop','faddp st(1),st(0)'),('sw','fnstsw word ptr [edi]'),('fxam','fxam')]:
        code,_=codes_for(asm,0x401000);functions.append(f'static void emitted_r2_{name}(void){{{code}}}')
    l=Lifter(precise_sbb=True,precise_carry=True);l._flag_state=('cmp','_flag_a, _flag_b')
    sbb='\n'.join(l.lift_instruction(decode('sbb edx,edx',0x401003)))
    seq=codes_for('imul eax,ecx',0x401000)[0]+'\n'+sbb+'\n'
    fixed,_,_=rewrite(seq,'sbb_codegen')
    functions.append('static void emitted_r2_sbb(void){'+fixed+'}')
    core=(ROOT/'android/host/core.c').read_text()
    span=re.search(r'int void_lift32_span\(.*?\n\}',core,re.S).group().replace('int void_lift32_span(','static int emitted_guest_span(')
    functions.append('''static uintptr_t review_span_begin,review_span_end;
static int void_vm_readable(uint32_t address,uint32_t bytes){return address>=review_span_begin && (uint64_t)address+bytes<=review_span_end;}
static int void_vm_writable(uint32_t address,uint32_t bytes){return void_vm_readable(address,bytes);}
'''+span+'''
int void_lift32_span(uintptr_t memory,unsigned bytes,unsigned write,uint32_t pc){
    return review_span_end ? emitted_guest_span(memory,bytes,write,pc) : 1;
}
''')
    for i,op in enumerate(('faddp','fsubp','fsubrp','fmulp','fdivp','fdivrp')):
        code,_=codes_for(op+' st(0)',0x401000)
        functions.append(f'static void emitted_r3_{i}(void){{{code}}}')
        raw=','.join(hex(b) for b in decode(op+' st(0)',0x401000).bytes)
        functions.append(f'''static void native_r3_{i}(double x,int64_t lower,int64_t exact,uint16_t cw,unsigned restore,uint8_t *env,int64_t *q){{
        uint8_t before[28];
        __asm__ volatile("fninit; fldcw %0; fildll %1"::"m"(cw),"m"(lower):"memory","st");
        if(exact)__asm__ volatile("fildll %0"::"m"(exact):"memory","st");
        else __asm__ volatile("fldl %0"::"m"(x):"memory","st");
        __asm__ volatile("fnstenv (%0); .byte {raw}; fnstenv (%1)"::"r"(before),"r"(env):"memory","st");
        if(restore)__asm__ volatile("fldenv (%0)"::"r"(before):"memory","st");
        __asm__ volatile("fistpll (%0); fninit"::"r"(q):"memory","st");
        }}''')
    (OUT/'math32_review.inc').write_text('\n'.join(functions))
def scoped_forms():
    fs=[]
    for m in ['div','idiv']:
        for r in ['al','ah','cl','ax','dx','cx','eax','edx','ecx','byte ptr [edi]','word ptr [edi]','dword ptr [edi]']:
            fs.append(dict(family='DIV/IDIV',asm=f'{m} {r}'))
    for r in ['cl','cx','ecx','byte ptr [edi]','word ptr [edi]','dword ptr [edi]']:fs.append(dict(family='MUL/IMUL',asm=f'imul {r}'))
    for r,q,size in [('ax','cx','word'),('eax','ecx','dword')]:
        for asm in [f'imul {r},{q}',f'imul {r},{q},-7',f'imul {r},{size} ptr [edi]',f'imul {r},{size} ptr [edi],-7']:
            fs.append(dict(family='MUL/IMUL',asm=asm))
    for m in ['pmaxsw','punpcklwd','punpckhwd','packssdw']:
        for s in ['xmm1','xmm0','xmmword ptr [edi]']:fs.append(dict(family='Packed integer',asm=f'{m} xmm0,{s}'))
    return fs
def fatal_probe():
    core=(ROOT/'android/host/core.c').read_text()
    trap=re.search(r'void void_lift_trap\(uint32_t address, const char \*instruction\)\n\{.*?\n\}',core,re.S).group()
    probe='''#include <stdarg.h>
#include <unistd.h>
#include "recomp_types.h"
uint32_t g_cur_func=0x00401000;
static uint32_t a=0x12345678,d=0x87654321;
static const char *void_thunk_name(uint32_t pc){(void)pc;return 0;}
static void void_fatal(const char *fmt,...){va_list ap;va_start(ap,fmt);vprintf(fmt,ap);va_end(ap);printf(" registers %08X %08X\\n",a,d);fflush(stdout);_exit(70);}
'''+trap+'''\nint main(void){lift32_divide(&a,&d,0,4,0,0xdeadbeef);return 1;}\n'''
    (OUT/'fatal_probe.c').write_text(probe)
    run(['wsl','-d','Ubuntu-22.04','--','clang','-O1','-fsanitize=undefined,float-cast-overflow','-fno-sanitize-recover=all','-I'+harness.linux(OUT),harness.linux(OUT/'fatal_probe.c'),'-lm','-o',harness.linux(OUT/'fatal_probe')])
    p=subprocess.run(['wsl','-d','Ubuntu-22.04','--',harness.linux(OUT/'fatal_probe')],capture_output=True,text=True)
    assert p.returncode==70 and 'guest trap at DEADBEEF' in p.stdout and '#DE zero divisor' in p.stdout and 'registers 12345678 87654321' in p.stdout,(p.returncode,p.stdout,p.stderr)
    print('PASS actual core.c fatal adapter: exit 70, PC logged, destinations untouched',flush=True)
def native_header_probe():
    if not (ROOT/'native/recomp_types.h').is_file() or not (ROOT/'tools/build_x86_incremental.py').is_file():return
    from build_x86_incremental import compiler_environment
    compiler,env,_=compiler_environment()
    source=OUT/'native_header_probe.c';obj=OUT/'native_header_probe.obj'
    source.write_text('#define RECOMP_GENERATED_CODE 1\n#include "'+(ROOT/'native/recomp_types.h').as_posix()+'"\nvoid probe(void){uint32_t ov;lift32_divide(&g_eax,&g_edx,1,4,0,0x401000);(void)lift32_imul(1,2,32,&ov);lift32_fninit();}\n')
    p=subprocess.run([str(compiler),'/nologo','/std:c11','/c','/I'+str(ROOT/'native'),str(source),'/Fo'+str(obj)],cwd=ROOT,env=env,capture_output=True,text=True)
    (OUT/'native-header-compile.log').write_text(p.stdout+p.stderr)
    assert p.returncode==0,p.stdout+p.stderr
    print('PASS Windows x86 runtime header: MSVC C11 compile',flush=True)
def arm_codegen_probe():
    from build_android import CLANG,TARGET
    functions=[]
    for i,f in enumerate(scoped_forms()):
        code,_=codes_for(f['asm'],0x401000)
        functions.append(f'void arm_probe_{i}(void){{{code}}}')
    for i,asm in enumerate(['pmaxsw mm0,mm1','punpcklwd mm0,mm1','punpckhwd mm0,mm1','packssdw mm0,mm1','pmaxsw mm0,qword ptr [edi]','punpcklwd mm0,qword ptr [edi]','punpckhwd mm0,qword ptr [edi]','packssdw mm0,qword ptr [edi]','fist word ptr [edi]','fistp dword ptr [edi]','fistp qword ptr [edi]','fisttp qword ptr [edi]','fscale','fnstenv [edi]','fldenv [edi]','fnsave [edi]','frstor [edi]','fninit','faddp st(0)','fsubp st(0)','fsubrp st(0)','fmulp st(0)','fdivp st(0)','fdivrp st(0)']):
        code,_=codes_for(asm,0x401000)
        functions.append(f'void arm_extra_{i}(void){{{code}}}')
    source=OUT/'arm_codegen.c';obj=OUT/'arm_codegen.o'
    source.write_text('#define RECOMP_GENERATED_CODE 1\n#include "'+(ROOT/'android/runtime/recomp_types.h').as_posix()+'"\nstatic uint32_t _flag_k,_flag_a,_flag_b,_cf;\n'+'\n'.join(functions))
    run([str(CLANG),'--target='+TARGET,'-O2','-fno-strict-aliasing','-ffp-contract=off','-c',str(source),'-o',str(obj)])
    print(f'PASS AArch64 NDK codegen: {len(functions)} repaired instruction functions',flush=True)
def real_sites_probe():
    inventory=AUDIT/'r1'/ROOT.name/'real-sites.tsv'
    if not inventory.is_file():return {}
    counts=collections.Counter()
    for row in csv.DictReader(inventory.open(encoding='utf-8'),delimiter='\t'):
        if row['mnemonic'] not in {'pmaxsw','punpcklwd','punpckhwd','packssdw','fnstenv','fldenv','fninit','fnsave','frstor'}:continue
        pc=int(row['pc'],16)
        for location in row['locations'].split(';'):
            path=ROOT/location.strip().rsplit(':',1)[0]
            text=path.read_text()
            assert f'void_lift_trap(0x{pc:08X}u,' not in text,(path,row['pc'])
            assert f'/* 0x{pc:08X}: {row["mnemonic"]} ' in text,(path,row['pc'])
        counts[row['mnemonic']]+=1
    print('PASS audited real sites: '+json.dumps(dict(counts)),flush=True)
    return dict(counts)
def main():
    p=argparse.ArgumentParser();p.add_argument('--cases',type=int,default=4096);p.add_argument('--full-harness',action='store_true');p.add_argument('--allow-known-out-of-scope',action='store_true');p.add_argument('--vendor',type=Path);a=p.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    replay=replay_tests()
    harness.prepare_header(ROOT,OUT)
    mmx=[]
    for i,m in enumerate(['pmaxsw','punpcklwd','punpckhwd','packssdw']):
        code,_=codes_for(f'{m} mm0,mm1',0x401000)
        mmx.append(f'static void emitted_mmx_{i}(void){{{code}}}')
        code,_=codes_for(f'{m} mm0,qword ptr [edi]',0x401000)
        mmx.append(f'static void emitted_mmx_mem_{i}(void){{{code}}}')
    fist_forms=['fist word ptr [edi]','fist dword ptr [edi]','fistp word ptr [edi]','fistp dword ptr [edi]','fistp qword ptr [edi]','fisttp word ptr [edi]','fisttp dword ptr [edi]','fisttp qword ptr [edi]']
    for i,asm in enumerate(fist_forms):
        code,_=codes_for(asm,0x401000)
        mmx.append(f'static void emitted_fist_{i}(void){{{code}}}')
    for name,asm in [('pop','faddp st(7),st(0)'),('stale','fadd st(0),st(1)')]:
        code,_=codes_for(asm,0x401000)
        mmx.append(f'static void emitted_shadow_{name}(void){{{code}}}')
    (OUT/'math32_lowerings.inc').write_text('\n'.join(mmx))
    from build_android import FPU_LOCAL,FPU_GLOBAL
    local_probe='''
static void emitted_local_status_probe(void) {
    double l_st[8]={0};int64_t l_st_i64[8]={0};int l_fp_top=0;uint16_t l_fpu_tw=0xffff;
    for(unsigned bias=0;bias<8;bias++)for(unsigned depth=0;depth<=8;depth++) {
        uint8_t env[28]={0},saved[28];uint16_t cw=0x037f,sw=bias<<11,tw=0xffff,native,native_tags;
        memcpy(env,&cw,2);memcpy(env+4,&sw,2);memcpy(env+8,&tw,2);
        __asm__ volatile("fninit; fldenv (%0)"::"r"(env):"memory","st","st(1)","st(2)","st(3)","st(4)","st(5)","st(6)","st(7)");
        for(unsigned i=0;i<depth;i++)__asm__ volatile("fld1":::"st");
        __asm__ volatile("fnstsw %0; fnstenv (%1); fninit":"=m"(native):"r"(saved):"memory","st","st(1)","st(2)","st(3)","st(4)","st(5)","st(6)","st(7)");
        memcpy(&native_tags,saved+8,2);
        g_fp_top=0;g_fpu_top_bias=bias;g_fpu_sw=0;g_fpu_cw=0x037f;void_fpu_cmp=1;l_fp_top=0;l_fpu_tw=0xffff;
        for(unsigned i=0;i<depth;i++)fp_push(1);
        for(unsigned i=0;i<8;i++){l_st[i]=1;l_st_i64[i]=0;}
        assert(lift32_status()==native);
        RECOMP_FP_OUT();assert(g_fpu_tw==native_tags && g_fp_top==(int)depth);
        assert((lift32_status)()==native);
    }
    lift32_fninit();
    g_fpu_tw=0xffcc;g_fpu_top_bias=4;g_fp_top=4;
    RECOMP_FP_IN(); fp_push(1); (void)fp_pop(); RECOMP_FP_OUT();
    assert(g_fpu_tw==0xffcc);
    /* A localized sign operation must never modify the global shadow before export. */
    l_st[0]=-(double)INT64_C(9007199254740993);l_st_i64[0]=-INT64_C(9007199254740993);
    g_st_i64[0]=123;
    LOCAL_SIGN_REGRESSION
    assert(l_st_i64[0]==INT64_C(9007199254740993) && g_st_i64[0]==123);
}
'''
    local_sign=codes_for('fabs',0x401000)[0].replace('g_st_i64','l_st_i64')
    local_probe=local_probe.replace('LOCAL_SIGN_REGRESSION',local_sign)
    (OUT/'math32_local_status.inc').write_text(FPU_LOCAL.decode()+local_probe+FPU_GLOBAL.decode())
    review_regressions()
    shutil.copyfile(ROOT/'tests/instruction_math32.c',OUT/'instruction_math32.c')
    inc=OUT/'recomp_types.h'
    # Runtime declarations are real; the harness supplies the host fatal adapter.
    compile=['wsl','-d','Ubuntu-22.04','--','clang','-O1','-g','-fno-strict-aliasing','-fsanitize=undefined,float-cast-overflow','-fno-sanitize-recover=all','-I'+harness.linux(OUT),harness.linux(OUT/'instruction_math32.c'),'-lm','-o',harness.linux(OUT/'instruction_math32')]
    run(compile);output=run(['wsl','-d','Ubuntu-22.04','--',harness.linux(OUT/'instruction_math32')]);fatal_probe();native_header_probe();arm_codegen_probe();real_sites=real_sites_probe()
    # Keep the original native bytes, comparison rules and UBSan configuration.
    # Focused tests use explicit integer width limits and random/edge guest
    # memory. The complete baseline audit keeps its original inputs unchanged.
    template=(AUDIT/'runner.c').read_text()
    template=template.replace('static volatile sig_atomic_t caught;', 'static volatile sig_atomic_t caught;\nuint16_t g_fpu_sw,g_fpu_tw;unsigned g_fpu_top_bias;\nvoid void_lift_trap(uint32_t pc,const char *reason){(void)pc;(void)reason;caught=SIGFPE;siglongjmp(escape,1);}')
    if not a.full_harness:
        edge='static const uint32_t edge[]={0,1,0xffffffffu,0x7f,0x80,0xff,0xff80,0x7fff,0x8000,0xffff,0xffff8000u,0x7fffffffu,0x80000000u,0x80000001u,0x7ffffffeu,0xffff7fffu,2,7,0x12345678u,0x87654321u};'
        template,n=re.subn(r'static const uint32_t edge\[\]=\{[^}]*\};',edge,template,count=1);assert n==1
        old='for(int j=0;j<8;j++)s->mem[j]=0xa5a5a5a5u;s->mem[0]=s->mx;'
        assert template.count(old)==1
        template=template.replace(old,'for(int j=0;j<8;j++)s->mem[j]=rnd();s->mem[0]=s->c;')
    harness.HERE=OUT/('full-audit' if a.full_harness else 'audit');harness.HERE.mkdir(exist_ok=True)
    (harness.HERE/'runner.c').write_text(template)
    if not a.full_harness:harness.forms=scoped_forms
    harness.project(ROOT,a.cases)
    result=json.loads((harness.HERE/ROOT.name/'result.json').read_text())
    failed=[f for f in result['cases'] if f['status']!='pass']
    outside={'FP arithmetic','RCP/RSQRT','CMP all predicates','COMI flags','Conversions','MXCSR','ROUND','Horizontal','Packed multiply/SAD'}
    reference={}
    if a.full_harness and a.allow_known_out_of_scope:
        reference={f['asm']:f for f in json.loads((AUDIT/ROOT.name/'result.json').read_text())['cases']}
    def unchanged_outside(f):
        old=reference.get(f['asm'])
        fields=['status','cases','failures','ub_failures','value_failures','mxcsr_failures','fault_failures']
        return f['family'] in outside and old is not None and all(f.get(k)==old.get(k) for k in fields)
    unexpected=[f for f in failed if not(a.full_harness and a.allow_known_out_of_scope and unchanged_outside(f))]
    summary={'replay':replay,'helper':output.strip(),'real_sites':real_sites,'input_profile':'original_audit' if a.full_harness else 'integer_limits_and_random_memory','forms':len(result['cases']),'cases':sum(f.get('cases',0) for f in result['cases']),'unexpected':len(unexpected),'failed':[{'asm':f['asm'],'family':f['family'],'status':f['status'],'failures':f.get('failures'),'error':f.get('error')} for f in failed]}
    (OUT/('full-summary.json' if a.full_harness else 'summary.json')).write_text(json.dumps(summary,indent=2))
    print(json.dumps({k:v for k,v in summary.items() if k!='failed'},indent=2))
    return int(bool(unexpected))
if __name__=='__main__':raise SystemExit(main())
