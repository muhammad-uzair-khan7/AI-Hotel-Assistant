from backend import agentdefine

# Provide a short "hotel facesheet" text string

agent = agentdefine()

# Ask it something
print(agent.run("Can I book a room from April 10 to April 13?"))