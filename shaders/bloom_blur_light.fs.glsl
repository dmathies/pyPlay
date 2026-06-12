#version 300 es
precision highp float;

in vec2 vTexCoords;
out vec4 fragColor;

uniform sampler2D sourceTex;
uniform vec2 dstTexelSize;

// Stacked gaussians with a sigma of 2
// https://www.desmos.com/calculator/kxmgqluwen
const float weights[7] = float[7](0.29724553, 0.13274385, 0.078418222, 0.051220101, 0.035599304, 0.025195965, 0.01801947);
const float sums[14] = float[14](.2972455, 0.42998938, 0.5084076, 0.5596277, 0.59522701, 0.62042297, 0.63844244, .7, .7, .7, .7, .7, .7, .7);

// Increase these to increase the blur radius
const int radius = 3; // 3-tap
const float sampleDist = 1.5;

void main() {
    vec2 uv = vTexCoords;
    vec2 off = dstTexelSize; // For a separable blur, one of these components will be set to zero in each pass

    vec3 result = vec3(0.);
    for (int i = -radius; i <= radius; i++) {
        vec2 pos = off * float(i) * sampleDist;
        result += texture(sourceTex, uv + pos).rgb * weights[abs(i)];
    }

    fragColor = vec4(result / (sums[radius * 2 + 1] * 0.7), 1.0);
}
