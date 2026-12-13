struct PS_INPUT {
half4 Interp0: TEXCOORD0;
half4 Interp1: TEXCOORD1;
half2 Interp2: TEXCOORD2;
half2 Interp3: TEXCOORD3;
half2 Interp4: TEXCOORD4;
half3 Interp5: TEXCOORD5;
#define Interpolator1D0 inp.Interp5.x
#define Interpolator2D0 inp.Interp2.xy
#define Interpolator2D1 inp.Interp3.xy
#define Interpolator2D2 inp.Interp4.xy
#define Interpolator4D0 inp.Interp0.xyzw
#define Interpolator4D1 inp.Interp1.xyzw
#ifdef profile_ps_3_0
half VFace : VFACE;
#endif
};

#if defined(profile_ps_1_1) || defined(profile_ps_1_2) || defined(profile_ps_1_3)
#define tex2Dprojected tex2D
#define tex3Dprojected tex3D
#else
#define tex2Dprojected tex2Dproj
#define tex3Dprojected tex3Dproj
#endif

#define ScreenUV ((half4)Interpolator4D0)
#define ScreenSUV ((half4)Interpolator4D1)
sampler BTextureNormalize;
#ifndef profile_ps_3_0
half3 NormalizeWithTexture(half3 val) { return (half3)texCUBE(BTextureNormalize, val).rgb * 2 - 1; }
#else
float3 NormalizeWithTexture(float3 val) { return normalize(val); }
half3 NormalizeWithTexture(half3 val) { return normalize(val); }
#endif

sampler Texture0;
sampler Texture1;

sampler ShadowTex;

const float4x3 InvWorldTransform;
const float4x3 WorldTransform;
const float4x3 WorldViewTransform;
const float4x4 FullTransform;
const float4 CameraPosition;
const bool BoolValue0;
const bool BoolValue1;
const float FloatValue0;
const float FloatValue1;
const float FloatValue2;
const float FloatValue3;
const float FloatValue4;
const float3 VectorValue0;

struct BumpUV {
half2 coord_;
half3 tangent_, binormal_;
half3 wtangent_, wbinormal_;
half3 camera_;
};
half2 bx2(half2 val) { return val * 2 - 1; }
half3 bx2(half3 val) { return val * 2 - 1; }
half3 sampleLightmap(sampler s, half2 coord) {
#ifdef hdr_enabled
half4 c = tex2D(s, coord);
return c.rgb * (half)pow(1.0273h, (half)(c.a * 255.0h));
#else
return tex2D(s, coord).rgb * 2;
#endif
}
half3 sampleLightmapPV(half4 val) {
#ifdef hdr_enabled
return val.rgb * (half)pow(1.0273h, (half)(val.a * 255.0h));
#else
return val.rgb * 2;
#endif
}
half3 sampleLightmapBiased(sampler s, half2 coord) {
#ifdef hdr_enabled
half4 c = tex2D(s, coord);
return bx2(c.rgb) * (half)pow(1.0273h, (half)(c.a * 255.0h));
#else
return bx2((half3)tex2D(s, coord).rgb) * 2;
#endif
}
half3 sampleLightmapBiasedPV(half4 val) {
#ifdef hdr_enabled
return bx2(val.rgb) * (half)pow(1.0273h, (half)(val.a * 255.0h));
#else
return bx2(val.rgb) * 2;
#endif
}
half3 sampleNormalMap(sampler s, half2 coord) {
half4 c = tex2D(s, coord);
half2 xy = bx2(half2(c.a, c.g));
return half3(xy.x, xy.y, sqrt(1.0h - saturate(dot(xy, xy))));
}
half3 MakeBinormal(half3 norm, half4 tangent) {
return cross(norm, tangent.xyz) * (1 - tangent.w * 2);
}
half CalcAttenuation(half dist, half atten) {
return 1 / (1 + dist * dist * atten);
}
static const float LightingScale = 1.0f;
static const float SRGrow = 0.1f;
static const float SRScale = 1 / (1 + 2 * SRGrow);

half4 AmbientColor;
static const int TotalLights = 0;

#define input0 output0
#define input1 output1
#define input2 output2
#define input3 output3
#define input4 output4
#define input5 output5
#define input6 output6
#define input7 output7
#define input8 output8
#define input9 output9
#define input10 output10
#define input11 output11
#define input12 output12
#define input13 output13
#define input14 output14
#define input15 output15
#define input16 output16
#define input17 output17
#define input18 output18
#define input19 output19
#define input20 output20
#define input21 output21
#define input22 output22
#define input23 output23
#define input24 output24
#define input25 output25
#define input26 output26
#define input27 output27

half4 FogColor;

half4 calcColor(const PS_INPUT inp) {
half3 output0 = half3(0, 0, 0);
half output1 = half(0);
half4 output2 = half4(input0, input1);
half2 output3 = Interpolator2D0;
half3 output4 = tex2D(Texture0, input3).rgb;
half2 output5 = Interpolator2D1;
half3 output6 = tex2D(Texture0, input5).rgb;
half output7 = tex2D(Texture0, input5).a;
half output8;
if (input7 < FloatValue1) {
half d = FloatValue1 - input7;
output8 = saturate(1 - d * FloatValue2);
}
else {
output8 = 1.0h;
}
half3 output9 = input4 * input8;
half2 output10 = Interpolator2D0;
half2 output11 = Interpolator2D2;
half3 output12 = tex2D(Texture1, input11).rgb;
half3 output13 = input9 * input12;
half3 output14 = VectorValue0;
half3 output15 = input13 * input14;
half3 output16 = input15 * FloatValue3;
half4 output17 = half4(input16, input1);
half output18 = FloatValue4;
half output19 = input18 * input8;
half output20 = dot(input4, half3(0.333333, 0.333333, 0.333333));
half output21 = input19 * input20;
half3 output22 = input14 * input21;
half4 output23 = half4(input22, input21);
half4 output24 = input17;
half4 output25 = input24;
half3 output26 = input25.rgb;
half output27 = input25.a;
return half4(input26, input27);
}

half3 calcFog(half3 color, half fog_alpha, const PS_INPUT inp) {
#ifndef DISABLE_INTERPOLATOR1D0
half dprod = Interpolator1D0;
half factor;
{
factor = saturate(FogColor.w - dprod);
}
return lerp(FogColor.rgb * fog_alpha, color, saturate(factor));
#else
return color;
#endif
}

half4 main(const PS_INPUT inp): COLOR {
half4 color = calcColor(inp);
half outa = color.a;
return half4(calcFog(color.rgb, color.a, inp), outa);
}