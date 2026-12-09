// Each beat gives an original atlas column and its hold in milliseconds.
// Long rests separate gestures. Each variation starts and ends on its home pose.
const strip = (row, ...beats) => beats.map(([column, duration]) => ({row, column, duration}));
const wink = {row:0, column:0, duration:235, wink:true};

export const expressions = {
  Neutral: [
    ['Soft blink', strip(0,[0,1500],[1,160],[2,75],[3,105],[4,120],[5,3300])],
    ['Look up', [...strip(0,[0,1800]), ...strip(9,[2,320],[1,960],[2,420]), ...strip(0,[0,3500])]],
    ['Settling glance', [...strip(0,[0,2200]), ...strip(9,[5,380],[6,760],[5,340]), ...strip(0,[0,2800])]]
  ],
  Happy: [
    ['Quiet delight', strip(3,[1,480],[2,1100],[1,420],[0,3600],[1,650])],
    ['Little greeting', strip(3,[1,700],[3,850],[1,520],[0,4100],[1,420])],
    ['Lingering smile', strip(3,[1,950],[2,1800],[3,650],[1,2800])]
  ],
  Thoughtful: [
    ['Weighing an idea', strip(8,[1,1350],[2,1250],[1,700],[0,2800],[1,460])],
    ['Eyes closed', strip(8,[1,1900],[2,240],[3,730],[2,240],[4,1400],[1,2200])],
    ['A second look', strip(8,[1,1200],[0,1100],[4,1000],[2,1050],[1,2800])]
  ],
  Sad: [
    ['Lowered gaze', strip(5,[1,1400],[2,680],[3,1250],[2,840],[1,2900])],
    ['Small bow', strip(5,[1,1500],[2,540],[3,540],[4,1100],[3,580],[5,780],[6,980],[1,2200])],
    ['Looking back up', strip(5,[1,1350],[6,900],[7,1350],[0,1150],[1,2800])]
  ],
  Playful: [
    ['Quick wink', [...strip(0,[0,520]),wink,...strip(0,[0,1300]),...strip(6,[0,460],[1,900],[0,440]),...strip(0,[0,2900])]],
    ['Sideways peek', [...strip(0,[0,1400]),...strip(9,[3,380],[4,760],[3,350]),...strip(0,[0,420]),wink,...strip(0,[0,3200])]],
    ['Who, me?', [...strip(0,[0,1100]),...strip(6,[0,500],[1,820],[2,620],[1,520],[0,550]),...strip(0,[0,3000])]]
  ],
  Concerned: [
    ['Searching glance', [...strip(6,[0,1400]),...strip(9,[5,430],[6,960],[5,460]),...strip(5,[0,700]),...strip(6,[0,3000])]],
    ['Hesitation', [...strip(6,[0,1800]),...strip(5,[7,500],[6,680],[1,580],[6,480],[7,620]),...strip(6,[0,3000])]],
    ['Listening closely', [...strip(6,[0,1500],[1,760],[4,950],[0,780]),...strip(5,[7,620]),...strip(6,[0,3000])]]
  ]
};

export function idleKey(name, index) {
  return 'idle-' + name + (index == null ? '' : '-' + index);
}
export const idleSequences = {};
for (const [name, variations] of Object.entries(expressions)) {
  idleSequences[idleKey(name)] = variations.flatMap(([, frames]) => frames);
  variations.forEach(([, frames], index) => { idleSequences[idleKey(name,index)] = frames; });
}
// Still portraits for people who use reduced motion.
for (const [name, pose] of Object.entries({
  Neutral:strip(0,[0,1000]), Happy:strip(3,[2,1000]), Thoughtful:strip(8,[1,1000]),
  Sad:strip(5,[1,1000]), Playful:[wink], Concerned:strip(6,[0,1000])
})) idleSequences[idleKey(name,'still')] = pose;
