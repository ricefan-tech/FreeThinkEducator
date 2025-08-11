<script setup lang="ts">
import * as d3 from 'd3'
import { reactive, ref } from 'vue'
// @ts-ignore
import { v4 } from 'uuid'
const activateQuestionSuggestion = true
interface Node {
  x: number
  y: number
  vx: number
  vy: number
  index: number
  id: string
  fx: number | null
  fy: number | null
  nodeType: string
  body: string
  bodyCompleted: boolean
  questions: string[]
  customQuestion?: string
}

interface Link {
  id: string
  index: number
  source: Node
  target: Node
}

let currNodeIndex = 0
let currLinkIndex = 0
const nodes: Node[] = reactive([
  {
    x: 200,
    y: 200,
    vx: 0,
    vy: 0,
    index: currNodeIndex++,
    fx: null,
    fy: null,
    nodeType: 'start',
    id: 'id1',
    body: '',
    bodyCompleted: false,
    questions: []
  }
])
const links: Link[] = reactive([])

const linkStrength = 0.3
const nodeStrength = -300

const simulation = ForceGraph(
  { nodes, links },
  {
    invalidation: new Promise(() => {}) // a promise to stop the simulation when the cell is re-run
  }
)

function ForceGraph(
  {
    nodes, // an iterable of node objects (typically [{id}, …])
    links // an iterable of link objects (typically [{source, target}, …])
  }: any,
  {
    invalidation // when this promise resolves, stop the simulation
  } = {} as any
) {
  const forceLink = d3.forceLink(links)
  forceLink.strength(0.3)
  forceLink.distance(200) // Set minimum link distance

  const forceNode = d3.forceManyBody()
  forceNode.strength(-300)

  const simulation = d3
    .forceSimulation(nodes)
    .force("collide", d3.forceCollide(150).strength(0.8)) // Add collision detection
    .force('link', forceLink)
    .force('charge', forceNode)
    .force('center', d3.forceCenter().strength(0.1))
  simulation.alphaTarget(0.3)
  simulation.alphaMin(0.01)
  simulation.alphaDecay(0.02)

  if (invalidation != null) invalidation.then(() => simulation.stop())

  // return Object.assign(svg.node(), { scales: { color } })
  return simulation
}

let dragElement = null as any
let dragOffset = null as any
let isDragging = false
let dragStartTime = 0

function dragStart(node: any, event: MouseEvent) {
  simulation.alphaTarget(0.3)
  simulation.restart()
  dragElement = node
  dragOffset = { x: node.x - event.clientX, y: node.y - event.clientY }
  isDragging = false
  dragStartTime = Date.now()
  dragged(event)
}

function dragged(event: MouseEvent) {
  if (!dragElement || !dragOffset) return
  
  // Mark as dragging if mouse moved more than a few pixels
  if (!isDragging && (Math.abs(event.clientX + dragOffset.x - dragElement.x) > 5 || Math.abs(event.clientY + dragOffset.y - dragElement.y) > 5)) {
    isDragging = true
  }
  
  dragElement.fx = event.clientX + dragOffset.x
  dragElement.fy = event.clientY + dragOffset.y
}

function dragEnd() {
  if (!dragElement) return
  simulation.alphaTarget(0)
  dragElement.fx = null
  dragElement.fy = null
  dragElement = null
  
  // Reset dragging state after a short delay to prevent click events
  setTimeout(() => {
    isDragging = false
  }, 100)
}

async function logStreamedText(
  url: string,
  prompt: string,
  deltaHandler: (delta: string) => void,
  doneHandler: () => void
): Promise<void> {
  try {
    const response = await fetch(url, {
      method: 'POST',
      headers: {
        // 'Accept': 'text/plain',
        // 'Content-Type': 'application/json', // Add the content type header
      },
      body: JSON.stringify({ prompt }) // Add the JSON body
    })

    if (!response.ok) {
      throw new Error(`HTTP error: ${response.status}`)
    }

    const reader = response.body?.getReader()

    if (!reader) {
      throw new Error('No ReadableStream found in the response')
    }

    const decoder = new TextDecoder('utf-8')

    // eslint-disable-next-line no-constant-condition
    while (true) {
      const { value, done } = await reader.read()

      if (done) {
        break
      }

      const chunk = decoder.decode(value, { stream: true })
      deltaHandler(chunk)
    }
  } catch (error: any) {
    console.error(`Error: ${error.message}`)
    doneHandler()
  }

  doneHandler()
}

function wiggle(val: number) {
  return val + Math.random() * val - val / 2
}

// const url = 'free-think-educator-ovgsq8iq6-maomaos-projects-9ea2e78d.vercel.app'
const url = import.meta.env.VITE_API_URL || 'http://localhost:3000/api/handler'
// logStreamedText(url, '100 words about love')
function createQuestions(statementNode: Node, questionStump: string | undefined = undefined) {
  if (statementNode.nodeType === 'start' && statementNode.body == '') return
  const force = getForceForNextNode(statementNode)
  const node = reactive({
    x: wiggle(statementNode.x) + force.vx,
    y: wiggle(statementNode.y) + force.vy,
    vx: 0,
    vy: 0,
    index: currNodeIndex++,
    fx: null,
    fy: null,
    nodeType: 'question',
    id: v4(),
    body: '',
    bodyCompleted: false,
    questions: []
  })

  insertNode(node)
  insertLink({ id: 'l1', index: currLinkIndex++, source: statementNode, target: node })

  const existingQuestions = links
    .filter(
      (link) =>
        link.source === statementNode &&
        link.target.nodeType === 'answer' &&
        link.target.bodyCompleted
    )
    .map((link) => link.target.body)
    .join('\n')

  let prompt = questionStump ? 
    `TOPIC_START\n${statementNode.body}\nTOPIC_END\nQUESTION_START${questionStump}QUESTION_END\nRefine the question in between QUESTION_START and QUESTION_END in a precise and consice way.`
    :`TOPIC_START\n${statementNode.body}\nTOPIC_END\nEXISTING_QUESTIONS_START${existingQuestions}EXISTING_QUESTIONS_END\nCreate a new, imaginative, non-obvious, question about the topic.`

  logStreamedText(
    url,
    prompt,
    (delta) => {
      node.body += delta
    },
    () => {
      node.bodyCompleted = true
    }
  )
}

function insertNode(node: Node | null = null) {
  if (node) {
    nodes.push(node)
  }
  simulation.alphaTarget(0.1)
  simulation.alphaMin(0.01)
  simulation.restart()
  const forceNode = d3.forceManyBody().distanceMax(1500)
  forceNode.strength(nodeStrength)
  simulation.force('charge', forceNode)
}

function insertLink(link: Link | null = null) {
  if (link) {
    links.push(link)
  }
  simulation.restart()
  const forceLink = d3.forceLink(links).distance(400)
  forceLink.strength(linkStrength)
  simulation.force('link', forceLink)
  // simulation.alphaTarget(0.3).restart()
}

function getForceForNextNode(prevNode: Node) {
  const possibleRadius = 100
  const getValInSquare = (val: number) => {
    return val + Math.random() * possibleRadius * 2 - possibleRadius
  }

  let vx = 0
  let vy = 0

  const prevPrevNode = links.find((link) => link.target === prevNode)?.source
  if (prevPrevNode === undefined) {
    vx = getValInSquare(prevNode.x)
    vy = getValInSquare(prevNode.y)
  } else {
    vx = prevNode.x - prevPrevNode.x
    vy = prevNode.y - prevPrevNode.y
  }

  const normalize = ({ vx, vy }: { vx: number; vy: number }) => {
    const norm = Math.sqrt(Math.pow(vx, 2) + Math.pow(vx, 2))
    return { vx: vx / norm, vy: vy / norm }
  }

  const force = normalize({ vx, vy })

  const multiplier = 100
  force.vx *= multiplier
  force.vy *= multiplier
  return force
}

function parseMarkdownList(markdownList: string): string[] {
  const lines = markdownList.split(/\r?\n/);
  const listItems: string[] = [];

  let listItem: string | null = null;

  for (const line of lines) {
    const match = line.match(/^(\s*)(?:[-*+]|[0-9]+[.)])\s+(.*)$/);
    if (match) {
      if (listItem) {
        listItems.push(listItem.replace(/^"(.*)"$/, '$1'));
      }
      listItem = match[2];
    } else if (listItem !== null) {
      listItem += ' ' + line.trim();
    }
  }

  if (listItem) {
    listItems.push(listItem.replace(/^"(.*)"$/, '$1'));
  }

  return listItems;
}


function createAnswers(questionNode: Node) {
  const force = getForceForNextNode(questionNode)
  const node = reactive({
    x: wiggle(questionNode.x) + force.vx,
    y: wiggle(questionNode.y) + force.vy,
    vx: 0,
    vy: 0,
    index: currNodeIndex++,
    fx: null,
    fy: null,
    nodeType: 'answer',
    id: v4(),
    body: '',
    bodyCompleted: false,
    questions: [] as string[]
  })

  insertNode(node)
  insertLink({ id: 'l1', index: currLinkIndex++, source: questionNode, target: node })

  const existingAnswers = links
    .filter(
      (link) =>
        link.source === questionNode &&
        link.target.nodeType === 'answer' &&
        link.target.bodyCompleted
    )
    .map((link) => link.target.body)
    .join('\n')

  logStreamedText(
    url,
    `QUESTION_START\n${questionNode.body}\nQUESTION_END\nEXISTING_ANSWERS_START${existingAnswers}EXISTING_ANSWERS_END\nCreate an informative and precise answer about the the content in between QUESTION_START and QUESTION_END. The answer must be concise and inspirational and open possibilities for further discussions. DO NOT raise questions back in the end!`,
    (delta) => {
      node.body += delta
    },
    () => {
      node.bodyCompleted = true

      if (!activateQuestionSuggestion) return

      // Generate questions

      let questions = ''

      logStreamedText(
        url,
        `STATEMENT_START\n${node.body}\nSTATEMENT_END\nCreate a list of three inspirational questions for this statement. Questions must be formulated short and precise using only few words.`,
        (delta) => {
          questions += delta
          node.questions = parseMarkdownList(questions)
        },
        () => {
        }
      )
    }
  )
}

function handleGenerationInvocation(node: Node) {
  if (node.nodeType === 'question' || node.nodeType === 'start') {
    createAnswers(node)
  } else {
    createQuestions(node)
  }
}

const panX = ref(0)
const panY = ref(0)

let panOffset = null as any
function startPan(event: MouseEvent) {
  if (panOffset) return
  panOffset = { x: panX.value - event.clientX, y: panY.value - event.clientY }
  pan(event)
}

function endPan(event: MouseEvent) {
  if (!panOffset) return
  pan(event)
  panOffset = null
}

function pan(event: MouseEvent) {
  if (!panOffset) return
  panX.value = event.clientX + panOffset.x
  panY.value = event.clientY + panOffset.y
}

/**
 * This event handler takes care of zoom and pan with the trackpad and the scroll wheel.
 *
 */
function handleBackgroundScroll(e: WheelEvent) {
  // This prevents the browser from scrolling/zooming the entire DOM
  e.preventDefault()

  const zooming = e.ctrlKey || e.metaKey
  if (zooming) {
    return
  } else {
    panX.value -= e.deltaX
    panY.value -= e.deltaY
  }
}
const demoNotificationIsVisible = ref(false)

setTimeout(() => {
  demoNotificationIsVisible.value = true
}, 700)
function resetSubtree(node: Node) {
  if (node.nodeType !== 'start') return
  if (node.bodyCompleted) return

  // Add all outgoing edges to the queue
  const queue: Link[] = [...links.filter((l) => l.source === node)]

  // Will hold all found children
  const foundChildren: Node[] = []

  // Will hold all found links
  const foundLinks: Link[] = []

  while (queue.length > 0) {
    // The first link in the queue
    const link = queue.shift()!
    foundLinks.push(link)

    // The child is the target of that link
    const child = link.target
    foundChildren.push(child)

    // Add all outgoing edges from that child to the list.
    queue.push(...links.filter((l) => l.source === child))
  }

  foundLinks.forEach((l) => {
    links.splice(links.indexOf(l), 1)
  })

  foundChildren.forEach((c) => {
    nodes.splice(nodes.indexOf(c), 1)
  })

  insertLink()
  insertNode()
}

function createPointedQuestion(node: Node, question?: string) {
  let q = question ?? '';
  createQuestions(node, q.includes('Free Thinker') ? undefined : question)
}

const predefinedFields = [
  { key: 'name', label: 'Name', value: '' },
  { key: 'age', label: 'Age', value: '' },
  { key: 'email', label: 'Email', value: '' }
]
const showPredefinedFields = ref(false)

// Custom text options for different click types
const customTextOptions = {
  learning: ['Study fundamentals', 'Practice exercises', 'Review concepts', 'Apply knowledge'],
  creative: ['Brainstorm ideas', 'Think outside the box', 'Explore possibilities', 'Innovate solutions'],
  analytical: ['Analyze data', 'Break down problems', 'Find patterns', 'Draw conclusions'],
  practical: ['Real-world application', 'Hands-on experience', 'Implementation steps', 'Best practices'],
  reflection: ['Self-assessment', 'What did I learn?', 'Areas for improvement', 'Next steps'],
  // Add more categories for variety
  exploratory: ['Discover connections', 'Investigate further', 'Ask deeper questions', 'Uncover hidden aspects'],
  collaborative: ['Discuss with others', 'Share insights', 'Get feedback', 'Build together'],
  experimental: ['Try different approaches', 'Test hypotheses', 'Prototype ideas', 'Learn by doing']
}

// Add function to get random custom text from different categories on clicks
function getRandomCustomText(excludeCategory?: string) {
  const categories = Object.keys(customTextOptions).filter(cat => cat !== excludeCategory)
  const randomCategory = categories[Math.floor(Math.random() * categories.length)]
  const options = customTextOptions[randomCategory as keyof typeof customTextOptions]
  const randomText = options[Math.floor(Math.random() * options.length)]
  return { text: randomText, category: randomCategory }
}

// Add click variations for nodes
const nodeClickVariations = [
  'Alternative perspective',
  'Different approach', 
  'New angle',
  'Fresh insight',
  'Another view',
  'Expanded thought'
]

// Add missing variables
const steps = [
  { type: 'input', label: 'What topic interests you?', value: '' },
  { type: 'select', label: 'Choose your approach', options: Object.keys(customTextOptions), value: '' },
  { type: 'input', label: 'What specifically do you want to explore?', value: '' },
  { type: 'select', label: 'Select your focus', options: ['Beginner', 'Intermediate', 'Advanced', 'Expert'], value: '' },
  { type: 'custom-select', label: 'What type of exploration?', value: '', clickType: '' }
]
const currentStep = ref(0)
let lastNode = nodes[0]

// Add a test link to verify rendering
setTimeout(() => {
  if (nodes.length >= 1) {
    // Add a simple test node to verify edge rendering
    const testNode = reactive({
      x: 400,
      y: 300,
      vx: 0,
      vy: 0,
      index: currNodeIndex++,
      fx: null,
      fy: null,
      nodeType: 'step',
      id: 'test-node',
      body: 'Test Node - Edge should connect here',
      bodyCompleted: true,
      questions: []
    })
    nodes.push(testNode)
    
    links.push({
      id: 'test-link',
      index: currLinkIndex++,
      source: nodes[0],
      target: testNode
    })
  }
}, 1000)

// Add all missing functions
function addStepNode(value: string, clickType?: string) {
  // Choose custom text based on click type or use the value directly
  let displayText = value;
  
  if (clickType && customTextOptions[clickType as keyof typeof customTextOptions]) {
    const options = customTextOptions[clickType as keyof typeof customTextOptions];
    const randomText = options[Math.floor(Math.random() * options.length)];
    displayText = `${value} → ${randomText}`;
  }
  
  // Calculate position relative to last node with some randomness for spreading
  const offsetX = 200 + Math.random() * 100 - 50; // 150-250 pixels away
  const offsetY = (Math.random() - 0.5) * 200; // Random Y offset
  
  // Always set the body to the value at creation, and never bind to a reactive value
  const newNode = reactive({
    x: lastNode.x + offsetX,
    y: lastNode.y + offsetY,
    vx: 0,
    vy: 0,
    index: currNodeIndex++,
    fx: null, // Don't fix position - let D3 handle it
    fy: null, // Don't fix position - let D3 handle it
    nodeType: 'step',
    id: v4(),
    body: displayText, // Set body ONCE here with custom text
    bodyCompleted: true,
    questions: []
  })
  nodes.push(newNode)
  
  // Create the link between nodes
  const newLink = reactive({
    id: v4(),
    index: currLinkIndex++,
    source: lastNode,
    target: newNode
  })
  links.push(newLink)
  
  // Update the D3 simulation with new link
  simulation.force('link', d3.forceLink(links).distance(200).strength(0.3))
  
  lastNode = newNode
  // Force D3 simulation to update positions
  simulation.alpha(1).restart()
}

function handleInputEnter() {
  if (steps[currentStep.value].type === 'input' && steps[currentStep.value].value.trim() !== '') {
    addStepNode(steps[currentStep.value].value)
    currentStep.value++
    // Clear the input for the next step (optional, for better UX)
    if (steps[currentStep.value] && steps[currentStep.value].type === 'input') {
      steps[currentStep.value].value = ''
    }
  }
}

function handleSelect(option: string) {
  steps[currentStep.value].value = option
  
  // For step 1 (approach selection), store the clickType for later use
  if (currentStep.value === 1) {
    steps[4].clickType = option // Store selected approach for custom-select step
  }
  
  // Add node with potential custom text based on context
  const clickType = currentStep.value === 1 ? option : undefined;
  addStepNode(option, clickType)
  currentStep.value++
}

// Add new function to handle custom text selection
function handleCustomTextClick(customText: string) {
  const previousApproach = steps[1].value; // Get the approach selected in step 1
  addStepNode(customText, previousApproach)
  currentStep.value++
}

// Function to handle right-click for alternative custom text
function handleRightClick(node: Node, event: MouseEvent) {
  if (isDragging) return // Don't trigger if we were dragging
  event.preventDefault()
  
  if (node.nodeType === 'step') {
    // Get random custom text from different categories
    const { text, category } = getRandomCustomText()
    
    // Create a new node with alternative text
    addStepNode(`${nodeClickVariations[Math.floor(Math.random() * nodeClickVariations.length)]}: ${text}`, category)
  }
}

// Function to cycle through different custom texts on multiple clicks
const clickCounts = ref<{[key: string]: number}>({})

function handleMultipleClicks(node: Node) {
  if (isDragging) return // Don't trigger if we were dragging
  
  const nodeId = node.id
  clickCounts.value[nodeId] = (clickCounts.value[nodeId] || 0) + 1
  
  if (node.nodeType === 'step' && clickCounts.value[nodeId] > 1) {
    // On multiple clicks, show different custom text
    const { text, category } = getRandomCustomText()
    const variation = nodeClickVariations[clickCounts.value[nodeId] % nodeClickVariations.length]
    
    // Create new node with cycled text
    addStepNode(`${variation}: ${text}`, category)
  }
}

// ...existing code...
</script>

<template>
  <div
    class="fixed inset-0 bg-gradient-to-tr from-gray-950 to-gray-700"
    @mousemove="
      dragged($event);
      pan($event)
    "
    @mouseup="
      dragEnd();
      endPan($event)
    "
    @mouseleave="
      dragEnd();
      endPan($event)
    "
    @mousedown="startPan($event)"
    @wheel="handleBackgroundScroll"
  >
    <!-- Single SVG for all lines -->
    <svg class="absolute w-full h-full" style="pointer-events: none; z-index: 1;">
      <line
        v-for="link in links"
        :key="link.id || JSON.stringify(link)"
        :x1="(link.source?.x || 0) + panX"
        :y1="(link.source?.y || 0) + panY"
        :x2="(link.target?.x || 0) + panX"
        :y2="(link.target?.y || 0) + panY"
        stroke="white"
        stroke-width="3"
        stroke-opacity="0.8"
      />
      <!-- Debug info -->
      <text x="10" y="30" fill="white" font-size="12">
        Nodes: {{ nodes.length }}, Links: {{ links.length }}
      </text>
    </svg>
    <div class="absolute w-full h-full" :style="{ transform: `translate(${panX}px, ${panY}px)` }">
      <div class="absolute inset-0">
        <div
          v-for="(node, idx) in nodes"
          @dblclick="node.nodeType !== 'start' ? handleGenerationInvocation(node) : undefined"
          @click="handleMultipleClicks(node)"
          @contextmenu="handleRightClick(node, $event)"
          @mousedown.stop="dragStart(node, $event)"
          :key="node.id"
          class="absolute p-4 rounded-md shadow-lg w-64 cursor-pointer ring transition-shadow hover:shadow-xl"
          :class="{
            'select-none cursor-move': dragElement !== null,
            'cursor-grab': dragElement === null,
            'cursor-grabbing': dragElement === node,
            'bg-blue-200/100 ring-blue-300 text-blue-900': node.nodeType === 'question',
            'bg-white ring-gray-200 text-black': node.nodeType === 'answer',
            'w-96 bg-purple-200 ring-purple-300  ': node.nodeType === 'start',
            'font-medium text-purple-900': node.nodeType === 'start' && node.body !== '',
            'bg-green-100 ring-green-300 text-green-900': node.nodeType === 'step'
          }"
          :style="{ left: `${node.x - 128}px`, top: `${node.y - 64}px` }"
        >
          <template v-if="idx === nodes.length - 1 && currentStep < steps.length">
            <!-- Stepper logic always on the last node -->
            <div v-if="steps[currentStep].type === 'input'">
              <input
                class="w-full bg-inherit text-inherit placeholder-purple-500 focus:outline-none mb-2"
                v-model="steps[currentStep].value"
                :placeholder="steps[currentStep].label"
                @keyup.enter="handleInputEnter"
                autofocus
              />
            </div>
            <div v-else-if="steps[currentStep].type === 'select'" class="flex flex-col gap-2 mt-2">
              <div class="mb-1">{{ steps[currentStep].label }}</div>
              <div class="flex gap-2 flex-wrap">
                <button
                  v-for="option in steps[currentStep].options"
                  :key="option"
                  class="bg-gray-200 rounded-md px-2 py-1 text-gray-600 text-xs hover:bg-gray-300"
                  @click="handleSelect(option)"
                >
                  {{ option }}
                </button>
              </div>
            </div>
            <div v-else-if="steps[currentStep].type === 'custom-select'" class="flex flex-col gap-2 mt-2">
              <div class="mb-1">{{ steps[currentStep].label }}</div>
              <div class="flex gap-2 flex-wrap mb-2">
                <button
                  v-for="customText in customTextOptions[steps[1].value as keyof typeof customTextOptions] || customTextOptions.learning"
                  :key="customText"
                  class="bg-blue-200 rounded-md px-2 py-1 text-blue-800 text-xs hover:bg-blue-300 transition-colors"
                  @click="handleCustomTextClick(customText)"
                >
                  {{ customText }}
                </button>
              </div>
              <div class="text-xs text-gray-500 mt-1">
                Click any option above for custom text based on your "{{ steps[1].value }}" approach
              </div>
            </div>
          </template>
          <template v-else>
            <div>{{ node.body }}</div>
          </template>
        </div>
      </div>
    </div>

    <div class="fixed inset-0 z-50 flex justify-between pointer-events-none">
      <!-- Need -->
      <div></div>
      <!-- Notification-wrapper -->
      <div
        class="p-4 transition-all transform"
        :class="{ 'translate-x-full': !demoNotificationIsVisible }"
      >
        <div
          class="bg-white rounded-md shadow-2xl p-6 w-full max-w-sm relative pointer-events-auto ring-1 ring-gray-200"
          :class="{}"
        >
          <div class="absolute top-3 right-3">
            <button class="w-5 h-5 text-gray-400" @click="demoNotificationIsVisible = false">
              <p>X</p>
            </button>
          </div>
          <h1 class="text-lg font-bold mb-3">Welcome to Inspirational Thinker!</h1>
          <p class="mb-3">
            Enter a topic, a subject or a field that you want to explore. Raise a question if necessary. Then, press enter or double click the card.
          </p>
          <p class="mb-3">
            Each time you double-click something, Free Thinker will think about that topic, give you related informations and raise questions to give you inspirations. Try it out!
          </p>
          <p class="text-gray-400">
            Note: This app does not store your information, but
            <a href="https://openai.com/policies/privacy-policy">OpenAI might</a>. Please do not
            enter personal information.
          </p>
        </div>
      </div>
    </div>
  </div>
</template>

<style>
.translate-x-notification {
  --tw-translate-x: 31rem;
}
</style>