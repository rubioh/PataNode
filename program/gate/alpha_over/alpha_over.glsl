#version 330 core
layout (location=0) out vec4 fragColor;

uniform vec2 iResolution;
uniform sampler2D iChannel0;
uniform sampler2D iChannel1;
uniform float opacity;
uniform float straight;

// Keep comments out of the declaration block above, and keep the word that
// starts each of those declarations out of the prose down here:
// ProgramsUniforms.addProgram parses this file by splitting on ";" and reads
// the third space-separated token of any chunk containing that word.
//
// iChannel0 is the top layer, iChannel1 shows through where it is
// transparent: the Porter-Duff "over" operator.
//
// Image Asset, Switch and Logo Cycle output premultiplied colour (rgb already
// multiplied by alpha), which is what "over" wants. Set straight to 1 when the
// top layer comes from a node that outputs straight alpha instead.
//
// opacity fades the top layer, revealing more of the bottom.

void main()
{
    vec2 uv = gl_FragCoord.xy / iResolution.xy;

    vec4 top = texture(iChannel0, uv);
    vec4 bottom = texture(iChannel1, uv);

    if (straight > 0.5) {
        top.rgb *= top.a;
    }
    top *= clamp(opacity, 0.0, 1.0);

    fragColor = top + bottom * (1.0 - top.a);
}
