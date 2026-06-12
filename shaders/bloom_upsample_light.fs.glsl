#version 300 es
precision highp float;

in vec2 vTexCoords;
out vec4 fragColor;

uniform sampler2D baseTex;
uniform sampler2D lowTex;
uniform vec2 lowTexelSize;

vec3 boxSample(sampler2D tex, vec2 uv, vec2 texelSize) {
    //vec4 off = texelSize.xyxy * vec4(-1.0, -1.0, 1.0, 1.0);
    vec4 off = texelSize.xyxy * vec4(-1.0, 0.0, 1.0, 0.0);

    vec3 result;
    /*result  = texture(tex, uv + off.xy).rgb;
    result += texture(tex, uv + off.zy).rgb;
    result += texture(tex, uv + off.xw).rgb;
    result += texture(tex, uv + off.zw).rgb;*/
    result  = texture(tex, uv + off.xy).rgb;
    result += texture(tex, uv + off.zy).rgb;
    result += texture(tex, uv + off.yx).rgb;
    result += texture(tex, uv + off.yz).rgb;

    return result * 0.25;
}

void main() {
    vec2 uv = vTexCoords;
    //vec3 base = boxSample(baseTex, uv, lowTexelSize * 0.5).rgb;
    vec3 base = texture(baseTex, uv).rgb * .8;
    vec3 low = boxSample(lowTex, uv, lowTexelSize).rgb;
    fragColor = vec4(base + low, 1.0);
}
